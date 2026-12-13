using AuthCore.Api;
using AuthCore.Data;
using AuthCore.Domain;
using AuthCore.Filters;
using AuthCore.Services;

var builder = WebApplication.CreateBuilder(args);

// JSON is snake_case on the wire, matching the Python implementation and
// contract/openapi.json. Nulls are written so a client can rely on the shape.
builder.Services.AddControllers()
    .AddJsonOptions(options =>
    {
        options.JsonSerializerOptions.PropertyNamingPolicy = SnakeCaseNamingPolicy.Instance;
        options.JsonSerializerOptions.DefaultIgnoreCondition =
            System.Text.Json.Serialization.JsonIgnoreCondition.Never;
    });

// Controllers, not minimal-API lambdas: the transport is a class per area, so a
// rule cannot hide in an anonymous function and the service layer stays the only
// place that knows about the domain.
builder.Services.AddSingleton(_ => Database.FromEnvironment());
builder.Services.AddSingleton<ItemService>();
builder.Services.AddSingleton<ItemTypeService>();
builder.Services.AddSingleton<LinkService>();
builder.Services.AddSingleton<RbacService>();
builder.Services.AddScoped<AdminKeyFilter>();

var app = builder.Build();

// ---------------------------------------------------------------- startup gate

// The authorization queries read `path`. A stale path would make the forward and
// reverse lookups disagree, so the service refuses to start instead of answering
// from damaged topology. The check is a startup gate, not a permanent
// constraint: `DB_CHECK_PATHS=False` skips it for a deliberate repair run.
var checkPaths = !string.Equals(
    Environment.GetEnvironmentVariable("DB_CHECK_PATHS"), "False", StringComparison.OrdinalIgnoreCase);

if (checkPaths)
{
    var items = app.Services.GetRequiredService<ItemService>();
    var problems = await items.CheckPathsAsync();
    if (problems.Count > 0)
    {
        var preview = string.Join(", ", problems.Take(5).Select(problem => problem.ItemId));
        Console.Error.WriteLine(
            $"src.DBDefinitions.runtime.TopologyError: {problems.Count} item(s) have an " +
            $"inconsistent materialized path: {preview}");
        Console.Error.WriteLine("ERROR:    Application startup failed. Exiting.");
        return 1;
    }
}

// ------------------------------------------------------------------- pipeline

app.Use(async (context, next) =>
{
    try
    {
        await next(context);
    }
    catch (ServiceException error)
    {
        // A rule violation must not surface as HTTP 500. The mapping is explicit
        // so a validation error, a missing entity and a conflict stay
        // distinguishable, exactly as in the Python implementation.
        context.Response.StatusCode = StatusFor(error.Code);
        await context.Response.WriteAsJsonAsync(
            new ErrorResponse(error.Message, error.Code, error.Location));
    }
});

app.MapControllers();

app.Run();
return 0;

static int StatusFor(string code) => code switch
{
    "reference_missing" => StatusCodes.Status422UnprocessableEntity,
    "reference_not_found" => StatusCodes.Status404NotFound,
    "subject_required" => StatusCodes.Status422UnprocessableEntity,
    "permission_scope_unknown" => StatusCodes.Status422UnprocessableEntity,
    "operation_duplicate" => StatusCodes.Status409Conflict,
    "operation_not_found" => StatusCodes.Status404NotFound,
    "role_type_operation_duplicate" => StatusCodes.Status409Conflict,
    "role_type_operation_not_found" => StatusCodes.Status404NotFound,
    "role_not_found" => StatusCodes.Status404NotFound,
    "role_invalid_window" => StatusCodes.Status422UnprocessableEntity,
    "link_invalid_window" => StatusCodes.Status422UnprocessableEntity,
    "tree_self_parent" => StatusCodes.Status409Conflict,
    "tree_cycle" => StatusCodes.Status409Conflict,
    "tree_use_move" => StatusCodes.Status409Conflict,
    "tree_path_readonly" => StatusCodes.Status409Conflict,
    "item_has_children" => StatusCodes.Status409Conflict,
    "item_has_roles" => StatusCodes.Status409Conflict,
    "item_is_subject" => StatusCodes.Status409Conflict,
    "item_has_links" => StatusCodes.Status409Conflict,
    "item_is_type" => StatusCodes.Status409Conflict,
    // An unclassified service failure is a rule violation, not a crash.
    _ => StatusCodes.Status409Conflict,
};


