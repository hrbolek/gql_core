using AuthCore.Api;
using AuthCore.Data;
using AuthCore.Services;
using Microsoft.AspNetCore.Mvc;

namespace AuthCore.Controllers;

/// <summary>
/// Liveness of the service and of its database.
/// </summary>
[ApiController]
[Route("health")]
public sealed class HealthController : ControllerBase
{
    private readonly Database _database;

    public HealthController(Database database)
    {
        _database = database;
    }

    /// <summary>
    /// Liveness of the service and of its database.
    /// </summary>
    /// <remarks>
    /// The database is actually queried, not just inspected: a container that is
    /// running but cannot reach PostgreSQL must not report healthy, or an
    /// orchestrator would keep routing traffic to it.
    /// </remarks>
    [HttpGet]
    public async Task<IActionResult> Get(CancellationToken cancellationToken)
    {
        var healthy = await _database.IsHealthyAsync(cancellationToken);
        return healthy
            ? Ok(new HealthReadResponse("ok", true))
            : StatusCode(
                StatusCodes.Status503ServiceUnavailable,
                new HealthReadResponse("unavailable", false));
    }
}
