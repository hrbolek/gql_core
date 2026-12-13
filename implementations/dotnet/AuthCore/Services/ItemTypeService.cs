using AuthCore.Data;
using AuthCore.Domain;
using Npgsql;

namespace AuthCore.Services;

/// <summary>
/// Item types and the links between items.
/// </summary>
/// <remarks>
/// <para>
/// <c>ItemTypeModel</c> is a joined-table subclass of <c>ItemModel</c>: a type is
/// an item that carries a name. The item row is created by
/// <see cref="ItemService"/>, which owns the tree rules; this service only adds
/// the type row and reads types back.
/// </para>
/// <para>
/// Links are the container / content relation. A link is crossed at most once
/// per authorization path and only when it is valid at the reference time.
/// Roles and links are independent: an expired link removes the path, it does
/// not touch any role.
/// </para>
/// </remarks>
public sealed class ItemTypeService
{
    private readonly Database _database;
    private readonly ItemService _items;

    public ItemTypeService(Database database, ItemService items)
    {
        _database = database;
        _items = items;
    }

    public sealed record ItemTypeRow(Guid Id, string Name, Guid? ParentId, Guid? TypeId);

    /// <summary>Create a type: an item row plus its type row, in one transaction.</summary>
    public async Task<ItemTypeRow> CreateAsync(
        Guid? id,
        string name,
        Guid? parentId,
        CancellationToken cancellationToken = default)
    {
        var item = await _items.CreateItemAsync(id, null, parentId, cancellationToken);

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "INSERT INTO item_types (id, name) VALUES (@id, @name)", connection);
        command.Parameters.AddWithValue("id", item.Id);
        command.Parameters.AddWithValue("name", NpgsqlTypes.NpgsqlDbType.Varchar, name);
        await command.ExecuteNonQueryAsync(cancellationToken);

        return new ItemTypeRow(item.Id, name, item.ParentId, item.TypeId);
    }

    public async Task<IReadOnlyList<ItemTypeRow>> AllAsync(
        CancellationToken cancellationToken = default)
    {
        return await ReadAsync(
            "SELECT t.id, t.name, i.parent_id, i.type_id " +
            "FROM item_types t JOIN items i ON i.id = t.id ORDER BY t.name",
            null,
            cancellationToken);
    }

    public async Task<ItemTypeRow?> GetAsync(
        Guid typeId,
        CancellationToken cancellationToken = default)
    {
        var rows = await ReadAsync(
            "SELECT t.id, t.name, i.parent_id, i.type_id " +
            "FROM item_types t JOIN items i ON i.id = t.id WHERE t.id = @id",
            typeId,
            cancellationToken);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>Direct subtypes of a type: the type tree is the item tree.</summary>
    public async Task<IReadOnlyList<ItemTypeRow>> SubtypesAsync(
        Guid typeId,
        CancellationToken cancellationToken = default)
    {
        return await ReadAsync(
            "SELECT t.id, t.name, i.parent_id, i.type_id " +
            "FROM item_types t JOIN items i ON i.id = t.id " +
            "WHERE i.parent_id = @id ORDER BY t.name",
            typeId,
            cancellationToken);
    }

    /// <summary>Items of a type.</summary>
    public async Task<IReadOnlyList<ItemService.ItemRow>> ItemsOfTypeAsync(
        Guid typeId,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT id, path, parent_id, type_id, created, lastchange " +
            "FROM items WHERE type_id = @id ORDER BY id",
            connection);
        command.Parameters.AddWithValue("id", typeId);

        var result = new List<ItemService.ItemRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(new ItemService.ItemRow(
                reader.GetGuid(0),
                reader.IsDBNull(1) ? null : reader.GetString(1),
                reader.IsDBNull(2) ? null : reader.GetGuid(2),
                reader.IsDBNull(3) ? null : reader.GetGuid(3),
                reader.IsDBNull(4) ? null : reader.GetDateTime(4),
                reader.IsDBNull(5) ? null : reader.GetDateTime(5)));
        }

        return result;
    }

    private async Task<IReadOnlyList<ItemTypeRow>> ReadAsync(
        string sql,
        Guid? id,
        CancellationToken cancellationToken)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(sql, connection);
        if (id is not null)
        {
            command.Parameters.AddWithValue("id", id.Value);
        }

        var result = new List<ItemTypeRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(new ItemTypeRow(
                reader.GetGuid(0),
                reader.GetString(1),
                reader.IsDBNull(2) ? null : reader.GetGuid(2),
                reader.IsDBNull(3) ? null : reader.GetGuid(3)));
        }

        return result;
    }
}

/// <summary>
/// Container / content links.
/// </summary>
public sealed class LinkService
{
    private readonly Database _database;

    public LinkService(Database database)
    {
        _database = database;
    }

    public sealed record LinkRow(
        Guid Id,
        Guid? ItemId,
        Guid? ContainerId,
        DateTime? StartDate,
        DateTime? EndDate)
    {
        /// <summary>Same rule as <c>LinkModel.valid</c>: a missing bound is no bound.</summary>
        public bool ValidAt(DateTime now)
        {
            if (StartDate is not null && EndDate is not null)
            {
                return StartDate <= now && now <= EndDate;
            }

            if (StartDate is not null)
            {
                return StartDate <= now;
            }

            if (EndDate is not null)
            {
                return now <= EndDate;
            }

            return true;
        }
    }

    public async Task<LinkRow> CreateAsync(
        Guid itemId,
        Guid containerId,
        DateTime? startDate,
        DateTime? endDate,
        CancellationToken cancellationToken = default)
    {
        if (startDate is not null && endDate is not null && startDate > endDate)
        {
            throw new ServiceException(
                "startdate must not be after enddate",
                "link_invalid_window",
                "LinkService.Create");
        }

        var linkId = Guid.NewGuid();
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            INSERT INTO links (id, item_id, container_id, startdate, enddate, created, lastchange)
            VALUES (@id, @item_id, @container_id, @startdate, @enddate, now(), now())
            """,
            connection);
        command.Parameters.AddWithValue("id", linkId);
        command.Parameters.AddWithValue("item_id", itemId);
        command.Parameters.AddWithValue("container_id", containerId);
        command.Parameters.AddWithValue("startdate", (object?)startDate ?? DBNull.Value);
        command.Parameters.AddWithValue("enddate", (object?)endDate ?? DBNull.Value);
        await command.ExecuteNonQueryAsync(cancellationToken);

        return new LinkRow(linkId, itemId, containerId, startDate, endDate);
    }

    /// <summary>
    /// Change the validity window of a link.
    /// </summary>
    /// <remarks>
    /// Roles are independent of links: ending a link removes the path, it does
    /// not touch any role.
    /// </remarks>
    public async Task<LinkRow> SetValidityAsync(
        Guid linkId,
        DateTime? startDate,
        DateTime? endDate,
        CancellationToken cancellationToken = default)
    {
        if (startDate is not null && endDate is not null && startDate > endDate)
        {
            throw new ServiceException(
                "startdate must not be after enddate",
                "link_invalid_window",
                "LinkService.SetValidity");
        }

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            UPDATE links SET startdate = @startdate, enddate = @enddate, lastchange = now()
             WHERE id = @id
            RETURNING id, item_id, container_id, startdate, enddate
            """,
            connection);
        command.Parameters.AddWithValue("id", linkId);
        command.Parameters.AddWithValue("startdate", (object?)startDate ?? DBNull.Value);
        command.Parameters.AddWithValue("enddate", (object?)endDate ?? DBNull.Value);

        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        if (!await reader.ReadAsync(cancellationToken))
        {
            throw new ServiceException(
                $"link '{linkId}' does not exist",
                "reference_not_found",
                "LinkService.SetValidity");
        }

        return Read(reader);
    }

    public async Task DeleteAsync(Guid linkId, CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "DELETE FROM links WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", linkId);
        var affected = await command.ExecuteNonQueryAsync(cancellationToken);

        if (affected == 0)
        {
            throw new ServiceException(
                $"link '{linkId}' does not exist",
                "reference_not_found",
                "LinkService.Delete");
        }
    }

    /// <summary>Members of a container.</summary>
    public async Task<IReadOnlyList<LinkRow>> MembersOfAsync(
        Guid containerId,
        bool validOnly,
        CancellationToken cancellationToken = default)
    {
        return await ReadAsync(
            "container_id = @id", containerId, validOnly, cancellationToken);
    }

    /// <summary>Containers an item belongs to.</summary>
    public async Task<IReadOnlyList<LinkRow>> ContainersOfAsync(
        Guid itemId,
        bool validOnly,
        CancellationToken cancellationToken = default)
    {
        return await ReadAsync("item_id = @id", itemId, validOnly, cancellationToken);
    }

    private async Task<IReadOnlyList<LinkRow>> ReadAsync(
        string where,
        Guid id,
        bool validOnly,
        CancellationToken cancellationToken)
    {
        var sql =
            "SELECT id, item_id, container_id, startdate, enddate FROM links " +
            $"WHERE {where}";
        if (validOnly)
        {
            sql += " AND (startdate IS NULL OR startdate <= now())" +
                   " AND (enddate IS NULL OR enddate >= now())";
        }

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(sql + " ORDER BY id", connection);
        command.Parameters.AddWithValue("id", id);

        var result = new List<LinkRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(Read(reader));
        }

        return result;
    }

    private static LinkRow Read(NpgsqlDataReader reader) =>
        new(reader.GetGuid(0),
            reader.IsDBNull(1) ? null : reader.GetGuid(1),
            reader.IsDBNull(2) ? null : reader.GetGuid(2),
            reader.IsDBNull(3) ? null : reader.GetDateTime(3),
            reader.IsDBNull(4) ? null : reader.GetDateTime(4));
}
