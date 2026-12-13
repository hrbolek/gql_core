using AuthCore.Api;
using AuthCore.Services;
using Microsoft.AspNetCore.Mvc;

namespace AuthCore.Controllers;

/// <summary>
/// Items, item types and links.
/// </summary>
/// <remarks>
/// A thin transport: every rule lives in the services. The paths, the payloads
/// and the status codes match <c>contract/openapi.json</c>, so a client written
/// against the Python implementation works here unchanged.
/// </remarks>
[ApiController]
[Route("")]
public sealed class ItemsController : ControllerBase
{
    private readonly ItemService _items;
    private readonly ItemTypeService _itemTypes;
    private readonly LinkService _links;

    public ItemsController(ItemService items, ItemTypeService itemTypes, LinkService links)
    {
        _items = items;
        _itemTypes = itemTypes;
        _links = links;
    }

    // ------------------------------------------------------------------ items

    [HttpGet("items/{itemId:guid}")]
    public async Task<IActionResult> GetItem(Guid itemId, CancellationToken cancellationToken)
    {
        var item = await _items.GetItemAsync(itemId, cancellationToken);
        return item is null
            ? NotFound(new { detail = "item not found" })
            : Ok(ToRead(item));
    }

    [HttpGet("items/{itemId:guid}/children")]
    public async Task<IActionResult> GetChildren(Guid itemId, CancellationToken cancellationToken)
    {
        var children = await _items.ChildrenAsync(itemId, cancellationToken);
        return Ok(children.Select(ToRead));
    }

    // ------------------------------------------------------------- item types

    [HttpGet("itemtypes")]
    public async Task<IActionResult> ListItemTypes(CancellationToken cancellationToken)
    {
        var types = await _itemTypes.AllAsync(cancellationToken);
        return Ok(types.Select(ToRead));
    }

    [HttpGet("itemtypes/{typeId:guid}")]
    public async Task<IActionResult> GetItemType(Guid typeId, CancellationToken cancellationToken)
    {
        var type = await _itemTypes.GetAsync(typeId, cancellationToken);
        return type is null
            ? NotFound(new { detail = "item type not found" })
            : Ok(ToRead(type));
    }

    [HttpGet("itemtypes/{typeId:guid}/subtypes")]
    public async Task<IActionResult> GetSubtypes(Guid typeId, CancellationToken cancellationToken)
    {
        var subtypes = await _itemTypes.SubtypesAsync(typeId, cancellationToken);
        return Ok(subtypes.Select(ToRead));
    }

    [HttpGet("itemtypes/{typeId:guid}/items")]
    public async Task<IActionResult> GetItemsOfType(Guid typeId, CancellationToken cancellationToken)
    {
        var items = await _itemTypes.ItemsOfTypeAsync(typeId, cancellationToken);
        return Ok(items.Select(ToRead));
    }

    // ------------------------------------------------------------------ links

    [HttpGet("containers/{containerId:guid}/members")]
    public async Task<IActionResult> GetMembers(
        Guid containerId,
        [FromQuery(Name = "valid_only")] bool? validOnly,
        CancellationToken cancellationToken)
    {
        var links = await _links.MembersOfAsync(
            containerId, validOnly == true, cancellationToken);
        return Ok(links.Select(ToRead));
    }

    [HttpGet("items/{itemId:guid}/containers")]
    public async Task<IActionResult> GetContainers(Guid itemId, CancellationToken cancellationToken)
    {
        var links = await _links.ContainersOfAsync(itemId, false, cancellationToken);
        return Ok(links.Select(ToRead));
    }

    // ---------------------------------------------------------------- mapping

    private static ItemReadResponse ToRead(ItemService.ItemRow item) =>
        new(item.Id, item.TypeId, item.ParentId, item.Created, item.LastChange);

    private static ItemTypeReadResponse ToRead(ItemTypeService.ItemTypeRow type) =>
        new(type.Id, type.Name, type.ParentId, type.TypeId);

    private static LinkReadResponse ToRead(LinkService.LinkRow link) =>
        new(link.Id,
            link.ItemId,
            link.ContainerId,
            link.StartDate,
            link.EndDate,
            link.ValidAt(DateTime.UtcNow));
}
