using AuthCore.Api;
using AuthCore.Domain;
using AuthCore.Services;
using Microsoft.AspNetCore.Mvc;

namespace AuthCore.Controllers;

/// <summary>
/// Roles, role types, operations and the permissions they grant.
/// </summary>
/// <remarks>
/// The read endpoints are open to any client that may see the organizational
/// structure; the write endpoints live under <c>/admin</c> and are guarded by
/// <see cref="AdminKeyFilter"/>.
/// </remarks>
[ApiController]
[Route("")]
public sealed class RbacController : ControllerBase
{
    private readonly RbacService _rbac;

    public RbacController(RbacService rbac)
    {
        _rbac = rbac;
    }

    // ------------------------------------------------------------- role types

    [HttpGet("roletypes")]
    public async Task<IActionResult> ListRoleTypes(CancellationToken cancellationToken)
    {
        var roleTypes = await _rbac.AllRoleTypesAsync(cancellationToken);
        return Ok(roleTypes.Select(row =>
            new RoleTypeReadResponse(row.Id, row.Name ?? string.Empty, row.ParentId)));
    }

    [HttpGet("roletypes/{roleTypeId:guid}/operations")]
    public async Task<IActionResult> ListOperationsOfRoleType(
        Guid roleTypeId,
        CancellationToken cancellationToken)
    {
        return Ok(await _rbac.OperationNamesOfAsync(roleTypeId, cancellationToken));
    }

    // ------------------------------------------------------------- operations

    [HttpGet("operations")]
    public async Task<IActionResult> ListOperations(CancellationToken cancellationToken)
    {
        var operations = await _rbac.AllOperationsAsync(cancellationToken);
        return Ok(operations.Select(row => new OperationReadResponse(row.Name, row.Description)));
    }

    [HttpGet("operations/{name}")]
    public async Task<IActionResult> GetOperation(string name, CancellationToken cancellationToken)
    {
        var operation = await _rbac.OperationByNameAsync(name, cancellationToken);
        return operation is null
            ? NotFound(new { detail = "operation not found" })
            : Ok(new OperationReadResponse(operation.Name, operation.Description));
    }

    // ------------------------------------------------------------------ roles

    [HttpGet("items/{itemId:guid}/roles")]
    public async Task<IActionResult> ListRolesOnItem(Guid itemId, CancellationToken cancellationToken)
    {
        var roles = await _rbac.RolesOnItemAsync(itemId, cancellationToken);
        return Ok(roles.Select(ToRead));
    }

    [HttpGet("subjects/{subjectId:guid}/roles")]
    public async Task<IActionResult> ListRolesOfSubject(
        Guid subjectId,
        CancellationToken cancellationToken)
    {
        var roles = await _rbac.RolesOfSubjectAsync(subjectId, cancellationToken);
        return Ok(roles.Select(ToRead));
    }

    // ------------------------------------------------------------ permissions

    /// <summary>
    /// Operations granted on an item, with the roles behind each of them.
    /// </summary>
    /// <remarks>
    /// This is a search over the permission set: it answers "what is granted on
    /// this item", not "what may one subject do". Use <c>POST /authorize</c> for
    /// a decision about a concrete subject.
    /// </remarks>
    [HttpGet("items/{itemId:guid}/operations")]
    public async Task<IActionResult> ListOperationsOnItem(
        Guid itemId,
        CancellationToken cancellationToken)
    {
        var grants = await _rbac.OperationsForItemAsync(itemId, cancellationToken);
        return Ok(new PermissionsReadResponse(
            itemId,
            grants.Select(grant => grant.Operation).ToList(),
            grants.Select(ToRead).ToList()));
    }

    /// <summary>
    /// Whether an operation is granted on an item at the given scope.
    /// </summary>
    /// <remarks>
    /// A search, not a decision: it answers "granted to anyone". Use
    /// <c>POST /authorize</c> when the question is about one concrete subject.
    /// </remarks>
    [HttpGet("items/{itemId:guid}/operations/{operationName}")]
    public async Task<IActionResult> IsGranted(
        Guid itemId,
        string operationName,
        [FromQuery(Name = "scope")] string? scope,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return UnknownScope(scope);
        }

        return Ok(await _rbac.IsGrantedAsync(
            itemId, operationName, parsed, null, cancellationToken));
    }

    /// <summary>
    /// Operations a subject may perform on an item.
    /// </summary>
    /// <remarks>
    /// The orientation is <c>subject -&gt; operation -&gt; item</c>: the subject
    /// is the actor, the item is the object acted upon.
    /// </remarks>
    [HttpGet("items/{itemId:guid}/subjects/{subjectId:guid}/operations")]
    public async Task<IActionResult> ListOperationsForSubjectOnItem(
        Guid itemId,
        Guid subjectId,
        [FromQuery(Name = "scope")] string? scope,
        CancellationToken cancellationToken)
    {
        if (!PermissionScopeExtensions.TryParse(scope ?? "direct", out var parsed))
        {
            return UnknownScope(scope);
        }

        var operations = await _rbac.OperationsForSubjectOnItemAsync(
            itemId, subjectId, parsed, cancellationToken);

        return Ok(new OperationsRead(
            itemId,
            subjectId,
            parsed.ToWire(),
            operations.OrderBy(name => name, StringComparer.Ordinal).ToList()));
    }

    // ---------------------------------------------------------------- mapping

    private static RoleReadResponse ToRead(RbacService.RoleRow role) =>
        new(role.Id,
            role.ItemId,
            role.SubjectId,
            role.RoleTypeId,
            role.Deputy,
            role.StartDate,
            role.EndDate,
            IsValid(role.StartDate, role.EndDate));

    private static GrantReadResponse ToRead(OperationGrant grant) =>
        new(grant.Operation, grant.RoleIds, grant.RoleTypeIds, grant.SubjectIds, grant.ItemIds);

    internal static bool IsValid(DateTime? startDate, DateTime? endDate)
    {
        var now = DateTime.UtcNow;
        if (startDate is not null && endDate is not null)
        {
            return startDate <= now && now <= endDate;
        }

        if (startDate is not null)
        {
            return startDate <= now;
        }

        if (endDate is not null)
        {
            return now <= endDate;
        }

        return true;
    }

    internal static IActionResult UnknownScope(string? scope) =>
        new UnprocessableEntityObjectResult(new
        {
            detail = $"unknown scope '{scope}', use direct, ancestors or containers",
        });
}
