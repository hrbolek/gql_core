using AuthCore.Api;
using AuthCore.Filters;
using AuthCore.Services;
using Microsoft.AspNetCore.Mvc;

namespace AuthCore.Controllers;

/// <summary>
/// Operations that change authorization data.
/// </summary>
/// <remarks>
/// <para>
/// Every endpoint here is guarded by <see cref="AdminKeyFilter"/>. The guard is
/// applied as a controller level filter, so a new action cannot be added
/// without it by accident.
/// </para>
/// <para>
/// The separation from the query endpoints is deliberate: a deployment that
/// forgets <c>ADMIN_API_KEY</c> does not expose writes at all, because the
/// filter rejects every request when no key is configured.
/// </para>
/// </remarks>
[ApiController]
[Route("admin")]
[ServiceFilter(typeof(AdminKeyFilter))]
public sealed class AdminController : ControllerBase
{
    private readonly ItemService _items;
    private readonly ItemTypeService _itemTypes;
    private readonly LinkService _links;
    private readonly RbacService _rbac;

    public AdminController(
        ItemService items,
        ItemTypeService itemTypes,
        LinkService links,
        RbacService rbac)
    {
        _items = items;
        _itemTypes = itemTypes;
        _links = links;
        _rbac = rbac;
    }

    // ------------------------------------------------------------- item types

    [HttpPost("itemtypes")]
    public async Task<IActionResult> CreateItemType(
        [FromBody] ItemTypeCreateRequest request,
        CancellationToken cancellationToken)
    {
        var type = await _itemTypes.CreateAsync(
            request.Id, request.Name, request.ParentId, cancellationToken);

        return Created(
            $"/itemtypes/{type.Id}",
            new ItemTypeReadResponse(type.Id, type.Name, type.ParentId, type.TypeId));
    }

    // ------------------------------------------------------------------ items

    /// <summary>
    /// Create an item.
    /// </summary>
    /// <remarks>
    /// <c>id</c> may be supplied so an item can mirror a record of another
    /// application and keep that record's identity. <c>path</c> is always
    /// computed by the service and is never accepted from a client.
    /// </remarks>
    [HttpPost("items")]
    public async Task<IActionResult> CreateItem(
        [FromBody] ItemCreateRequest request,
        CancellationToken cancellationToken)
    {
        var item = await _items.CreateItemAsync(
            request.Id, request.TypeId, request.ParentId, cancellationToken);

        return Created($"/items/{item.Id}", ToRead(item));
    }

    /// <summary>
    /// Move an item under another parent and rewrite the paths below it.
    /// </summary>
    /// <remarks>
    /// Cycles are refused: an item cannot become its own parent, nor be moved
    /// under its own descendant. The whole operation runs in one transaction.
    /// </remarks>
    [HttpPost("items/{itemId:guid}/move")]
    public async Task<IActionResult> MoveItem(
        Guid itemId,
        [FromBody] MoveItemRequest request,
        CancellationToken cancellationToken)
    {
        var item = await _items.MoveAsync(itemId, request.NewParentId, cancellationToken);
        return Ok(ToRead(item));
    }

    /// <summary>
    /// Delete an item.
    /// </summary>
    /// <remarks>
    /// Refused when the item still has children, roles or links, so a delete
    /// never silently orphans authorization data.
    /// </remarks>
    [HttpDelete("items/{itemId:guid}")]
    public async Task<IActionResult> DeleteItem(Guid itemId, CancellationToken cancellationToken)
    {
        await _items.DeleteSafelyAsync(itemId, cancellationToken);
        return NoContent();
    }

    // ------------------------------------------------------------------ links

    [HttpPost("links")]
    public async Task<IActionResult> CreateLink(
        [FromBody] LinkCreateRequest request,
        CancellationToken cancellationToken)
    {
        var link = await _links.CreateAsync(
            request.ItemId,
            request.ContainerId,
            request.StartDate,
            request.EndDate,
            cancellationToken);

        return Created($"/links/{link.Id}", ToRead(link));
    }

    /// <summary>
    /// Change the validity window of a link.
    /// </summary>
    /// <remarks>
    /// Roles are independent of links: ending a link removes the path, it does
    /// not touch any role.
    /// </remarks>
    [HttpPatch("links/{linkId:guid}")]
    public async Task<IActionResult> SetLinkValidity(
        Guid linkId,
        [FromBody] LinkValidityRequest request,
        CancellationToken cancellationToken)
    {
        var link = await _links.SetValidityAsync(
            linkId, request.StartDate, request.EndDate, cancellationToken);
        return Ok(ToRead(link));
    }

    [HttpDelete("links/{linkId:guid}")]
    public async Task<IActionResult> DeleteLink(Guid linkId, CancellationToken cancellationToken)
    {
        await _links.DeleteAsync(linkId, cancellationToken);
        return NoContent();
    }

    // ------------------------------------------------------------- role types

    [HttpPost("roletypes")]
    public async Task<IActionResult> CreateRoleType(
        [FromBody] RoleTypeCreateRequest request,
        CancellationToken cancellationToken)
    {
        var id = await _rbac.CreateRoleTypeAsync(
            request.Id, request.Name, request.ParentId, cancellationToken);

        return Created(
            $"/roletypes/{id}",
            new RoleTypeReadResponse(id, request.Name, request.ParentId));
    }

    // ------------------------------------------------------------- operations

    [HttpPost("operations")]
    public async Task<IActionResult> CreateOperation(
        [FromBody] OperationCreateRequest request,
        CancellationToken cancellationToken)
    {
        await _rbac.CreateOperationAsync(request.Name, request.Description, cancellationToken);
        return Created(
            $"/operations/{request.Name}",
            new OperationReadResponse(request.Name, request.Description));
    }

    /// <summary>Grant an operation to a role type.</summary>
    [HttpPost("roletypes/{roleTypeId:guid}/operations")]
    public async Task<IActionResult> AssignOperation(
        Guid roleTypeId,
        [FromBody] OperationAssignRequest request,
        CancellationToken cancellationToken)
    {
        await _rbac.AssignOperationAsync(roleTypeId, request.OperationName, cancellationToken);
        return Created(
            $"/roletypes/{roleTypeId}/operations",
            await _rbac.OperationNamesOfAsync(roleTypeId, cancellationToken));
    }

    [HttpDelete("roletypes/{roleTypeId:guid}/operations/{operationName}")]
    public async Task<IActionResult> UnassignOperation(
        Guid roleTypeId,
        string operationName,
        CancellationToken cancellationToken)
    {
        await _rbac.UnassignOperationAsync(roleTypeId, operationName, cancellationToken);
        return NoContent();
    }

    // ------------------------------------------------------------------ roles

    /// <summary>
    /// Create a role.
    /// </summary>
    /// <remarks>
    /// <c>subject_id</c> is required: a role without a holder can never grant
    /// anything, and the database column is <c>NOT NULL</c>.
    /// </remarks>
    [HttpPost("roles")]
    public async Task<IActionResult> CreateRole(
        [FromBody] RoleCreateRequest request,
        CancellationToken cancellationToken)
    {
        var roleId = await _rbac.CreateRoleAsync(
            request.ItemId,
            request.SubjectId,
            request.RoleTypeId,
            request.Deputy,
            request.StartDate,
            request.EndDate,
            cancellationToken);

        return Created($"/roles/{roleId}", new RoleReadResponse(
            roleId,
            request.ItemId,
            request.SubjectId,
            request.RoleTypeId,
            request.Deputy,
            request.StartDate,
            request.EndDate,
            RbacController.IsValid(request.StartDate, request.EndDate)));
    }

    /// <summary>
    /// Delete one role.
    /// </summary>
    /// <remarks>
    /// A permission granted by another valid role survives, because the
    /// permission set is derived from all roles, not from one of them.
    /// </remarks>
    [HttpDelete("roles/{roleId:guid}")]
    public async Task<IActionResult> RevokeRole(Guid roleId, CancellationToken cancellationToken)
    {
        await _rbac.RevokeRoleAsync(roleId, cancellationToken);
        return NoContent();
    }

    /// <summary>Change the validity window of a role.</summary>
    [HttpPatch("roles/{roleId:guid}")]
    public async Task<IActionResult> SetRoleValidity(
        Guid roleId,
        [FromBody] RoleValidityRequest request,
        CancellationToken cancellationToken)
    {
        var role = await _rbac.SetRoleValidityAsync(
            roleId, request.StartDate, request.EndDate, cancellationToken);

        return Ok(new RoleReadResponse(
            role.Id,
            role.ItemId,
            role.SubjectId,
            role.RoleTypeId,
            role.Deputy,
            role.StartDate,
            role.EndDate,
            RbacController.IsValid(role.StartDate, role.EndDate)));
    }

    // ---------------------------------------------------------------- mapping

    private static ItemReadResponse ToRead(ItemService.ItemRow item) =>
        new(item.Id, item.TypeId, item.ParentId, item.Created, item.LastChange);

    private static LinkReadResponse ToRead(LinkService.LinkRow link) =>
        new(link.Id,
            link.ItemId,
            link.ContainerId,
            link.StartDate,
            link.EndDate,
            link.ValidAt(DateTime.UtcNow));
}

