using AuthCore.Api;
using AuthCore.Domain;
using AuthCore.Services;
using Microsoft.AspNetCore.Mvc;

namespace AuthCore.Controllers;

/// <summary>
/// Authorization decisions and the three directions of a permission query.
/// </summary>
/// <remarks>
/// These are the endpoints an integrating application calls at runtime. They
/// need no admin key: they only read, and they never reveal more than the
/// permission set of the subject or item they are asked about.
/// </remarks>
[ApiController]
[Route("")]
public sealed class AuthorizationController : ControllerBase
{
    private readonly RbacService _rbac;

    public AuthorizationController(RbacService rbac)
    {
        _rbac = rbac;
    }

    /// <summary>
    /// Decide an operation for one or many items in a single round trip.
    /// </summary>
    /// <remarks>
    /// This is the entry point for external applications. A list of items is
    /// decided with one query instead of one request per item.
    /// <c>explain=true</c> adds the roles that produced each positive decision.
    /// </remarks>
    [HttpPost("authorize")]
    public async Task<IActionResult> Authorize(
        [FromBody] AuthorizeRequest request,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(request.Scope, out var scope))
        {
            return RbacController.UnknownScope(request.Scope);
        }

        if (request.ItemIds.Count == 0 || request.ItemIds.Count > Limits.MaxBatchSize)
        {
            return BatchSizeError("item_ids", Limits.MaxBatchSize);
        }

        var result = await _rbac.AuthorizeManyAsync(
            request.ItemIds,
            request.Operation,
            scope,
            request.SubjectId,
            request.Explain,
            cancellationToken);

        return Ok(new AuthorizeResponse(
            result.Operation,
            result.Scope.ToWire(),
            result.Allowed,
            result.Denied,
            result.Grants.Select(ToRead).ToList()));
    }

    /// <summary>
    /// Decide many subject/operation pairs on one item in a single round trip.
    /// </summary>
    /// <remarks>
    /// This is the shape an application needs when it renders one record and
    /// asks several questions about it: "may A read it, may B approve it?".
    /// </remarks>
    [HttpPost("items/{itemId:guid}/authorize")]
    public async Task<IActionResult> AuthorizePairs(
        Guid itemId,
        [FromBody] PairsAuthorizeRequest request,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(request.Scope, out var scope))
        {
            return RbacController.UnknownScope(request.Scope);
        }

        if (request.Queries.Count == 0 || request.Queries.Count > Limits.MaxBatchSize)
        {
            return BatchSizeError("queries", Limits.MaxBatchSize);
        }

        var result = await _rbac.AuthorizePairsAsync(
            itemId,
            request.Queries
                .Select(query => new PermissionQuery(query.SubjectId, query.Operation))
                .ToList(),
            scope,
            request.Explain,
            cancellationToken);

        return Ok(new PairsAuthorizeResponse(
            itemId,
            result.Scope.ToWire(),
            result.Decisions.Select(decision => new PermissionDecisionRead(
                decision.SubjectId,
                decision.Operation,
                decision.Allowed,
                decision.Grants.Select(ToRead).ToList())).ToList()));
    }

    /// <summary>
    /// Subjects that hold a role on an item, with the operations granted.
    /// </summary>
    /// <remarks>Answers "who may do something with this item?".</remarks>
    [HttpGet("items/{itemId:guid}/subjects")]
    public async Task<IActionResult> ListSubjectsOnItem(
        Guid itemId,
        [FromQuery(Name = "subject_type_id")] Guid? subjectTypeId,
        [FromQuery(Name = "scope")] string? scope,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return RbacController.UnknownScope(scope);
        }

        var grants = await _rbac.SubjectsOnItemAsync(
            itemId, subjectTypeId, parsed, null, cancellationToken);

        return Ok(new SubjectsOnItemRead(
            itemId,
            parsed.ToWire(),
            grants.Select(grant => new SubjectGrantRead(
                grant.SubjectId, grant.Operations)).ToList()));
    }

    /// <summary>
    /// Items a subject holds a role on, with the operations granted.
    /// </summary>
    /// <remarks>
    /// Answers "what may this subject do, and where?". With
    /// <c>scope=ancestors</c> the result also contains the descendants of every
    /// item the subject has a role on, because a role on a parent grants on its
    /// children.
    /// </remarks>
    [HttpGet("subjects/{subjectId:guid}/items")]
    public async Task<IActionResult> ListItemsOfSubject(
        Guid subjectId,
        [FromQuery(Name = "item_type_id")] Guid? itemTypeId,
        [FromQuery(Name = "scope")] string? scope,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return RbacController.UnknownScope(scope);
        }

        var grants = await _rbac.ItemsOfSubjectAsync(
            subjectId, itemTypeId, parsed, null, cancellationToken);

        return Ok(new ItemsOfSubjectRead(
            subjectId,
            parsed.ToWire(),
            grants.Select(grant => new ItemGrantRead(
                grant.ItemId, grant.Operations)).ToList()));
    }

    /// <summary>
    /// Every path that grants an operation to a subject on an item.
    /// </summary>
    /// <remarks>
    /// One record per source role, so a permission derived from several roles or
    /// containers is visible in full. The decision itself is not affected.
    /// </remarks>
    [HttpGet("items/{itemId:guid}/subjects/{subjectId:guid}/explain")]
    public async Task<IActionResult> Explain(
        Guid itemId,
        Guid subjectId,
        [FromQuery(Name = "operation")] string operationName,
        [FromQuery(Name = "scope")] string? scope,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return RbacController.UnknownScope(scope);
        }

        var paths = await _rbac.ExplainAsync(
            subjectId, itemId, operationName, parsed, cancellationToken);

        return Ok(new ExplainRead(
            subjectId,
            itemId,
            operationName,
            parsed.ToWire(),
            paths.Select(path => new EffectivePermissionRead(
                path.SubjectId,
                path.ItemId,
                path.OperationName,
                path.RoleId,
                path.RoleTypeId,
                path.GrantedOnItemId,
                path.Path.ToWire())).ToList()));
    }

    // ---------------------------------------------------------------- lookups

    /// <summary>
    /// Identifiers of items on which a subject may do an operation.
    /// </summary>
    /// <remarks>
    /// Meant for building authorization filters in external systems: identifiers
    /// only, never the other operations.
    /// </remarks>
    [HttpGet("lookup/items")]
    public async Task<IActionResult> LookupItems(
        [FromQuery(Name = "subject_id")] Guid subjectId,
        [FromQuery(Name = "operation")] string operationName,
        [FromQuery(Name = "item_type_id")] Guid? itemTypeId,
        [FromQuery(Name = "scope")] string? scope,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return RbacController.UnknownScope(scope);
        }

        var itemIds = await _rbac.LookupItemsAsync(
            subjectId, operationName, itemTypeId, parsed, cancellationToken);

        return Ok(new LookupItemsRead(
            subjectId,
            operationName,
            parsed.ToWire(),
            itemIds.OrderBy(id => id).ToList()));
    }

    /// <summary>
    /// Identifiers of subjects that may do an operation on an item.
    /// </summary>
    /// <remarks>Meant for finding approvers, delegates or authorized agents.</remarks>
    [HttpGet("lookup/subjects")]
    public async Task<IActionResult> LookupSubjects(
        [FromQuery(Name = "item_id")] Guid itemId,
        [FromQuery(Name = "operation")] string operationName,
        [FromQuery(Name = "subject_type_id")] Guid? subjectTypeId,
        [FromQuery(Name = "scope")] string? scope,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return RbacController.UnknownScope(scope);
        }

        var subjectIds = await _rbac.LookupSubjectsAsync(
            itemId, operationName, subjectTypeId, parsed, cancellationToken);

        return Ok(new LookupSubjectsRead(
            itemId,
            operationName,
            parsed.ToWire(),
            subjectIds.OrderBy(id => id).ToList()));
    }

    // ------------------------------------------------------------- pagination

    /// <summary>
    /// Paged items of a subject, ordered by item identifier.
    /// </summary>
    /// <remarks>
    /// All authorization filters and de-duplication run before paging, so a page
    /// never disagrees with the full result.
    /// </remarks>
    [HttpGet("subjects/{subjectId:guid}/items/page")]
    public async Task<IActionResult> PageItemsOfSubject(
        Guid subjectId,
        [FromQuery(Name = "item_type_id")] Guid? itemTypeId,
        [FromQuery(Name = "scope")] string? scope,
        [FromQuery(Name = "operation")] string[]? operationNames,
        [FromQuery(Name = "limit")] int? limit,
        [FromQuery(Name = "offset")] int? offset,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return RbacController.UnknownScope(scope);
        }

        var page = await _rbac.ItemsOfSubjectPageAsync(
            subjectId,
            itemTypeId,
            parsed,
            operationNames,
            Math.Clamp(limit ?? 100, 1, 1000),
            Math.Max(offset ?? 0, 0),
            cancellationToken);

        return Ok(new ItemsOfSubjectPageRead(
            subjectId,
            parsed.ToWire(),
            new PageMeta(page.Total, page.Limit, page.Offset),
            page.Items.Select(grant => new ItemGrantRead(
                grant.ItemId, grant.Operations)).ToList()));
    }

    /// <summary>Paged subjects of an item, ordered by subject identifier.</summary>
    [HttpGet("items/{itemId:guid}/subjects/page")]
    public async Task<IActionResult> PageSubjectsOnItem(
        Guid itemId,
        [FromQuery(Name = "subject_type_id")] Guid? subjectTypeId,
        [FromQuery(Name = "scope")] string? scope,
        [FromQuery(Name = "operation")] string[]? operationNames,
        [FromQuery(Name = "limit")] int? limit,
        [FromQuery(Name = "offset")] int? offset,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return RbacController.UnknownScope(scope);
        }

        var page = await _rbac.SubjectsOnItemPageAsync(
            itemId,
            subjectTypeId,
            parsed,
            operationNames,
            Math.Clamp(limit ?? 100, 1, 1000),
            Math.Max(offset ?? 0, 0),
            cancellationToken);

        return Ok(new SubjectsOnItemPageRead(
            itemId,
            parsed.ToWire(),
            new PageMeta(page.Total, page.Limit, page.Offset),
            page.Items.Select(grant => new SubjectGrantRead(
                grant.SubjectId, grant.Operations)).ToList()));
    }

    // ---------------------------------------------------------------- helpers

    private static IActionResult BatchSizeError(string field, int maximum) =>
        new UnprocessableEntityObjectResult(new
        {
            detail = $"{field} must contain between 1 and {maximum} entries",
        });

    private static GrantReadResponse ToRead(OperationGrant grant) =>
        new(grant.Operation, grant.RoleIds, grant.RoleTypeIds, grant.SubjectIds, grant.ItemIds);
}
