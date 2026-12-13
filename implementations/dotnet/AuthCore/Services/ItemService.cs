using AuthCore.Data;
using AuthCore.Domain;
using Npgsql;

namespace AuthCore.Services;

/// <summary>
/// Items, their types and the links between them.
/// </summary>
/// <remarks>
/// <para>
/// <c>parent_id</c> is authoritative and <c>path</c> is derived from it. Both
/// are written only by <see cref="CreateItemAsync"/> and <see cref="MoveAsync"/>,
/// which enforce the cycle and path rules. Everything else refuses to touch
/// them, otherwise the forward and reverse hierarchy lookups would disagree and
/// a permission could be derived from a stale path.
/// </para>
/// <para>
/// The rules here mirror <c>ItemService</c> of the Python implementation line by
/// line. They are not an interpretation: the conformance contract checks both
/// implementations against the same expectations.
/// </para>
/// </remarks>
public sealed class ItemService
{
    /// <summary>Columns that describe the position of an item in the tree.</summary>
    public static readonly string[] TreeAttributes = { "parent_id", "path" };

    private readonly Database _database;

    public ItemService(Database database)
    {
        _database = database;
    }

    /// <summary>
    /// Refuse a payload that tries to write the tree position directly.
    /// </summary>
    /// <remarks>
    /// Every write path funnels through here, so a caller cannot reach the
    /// columns through an extra value, a CLI payload or an input model.
    /// </remarks>
    public static void RejectTreeAttributes(IEnumerable<string>? attributes, string location)
    {
        if (attributes is null)
        {
            return;
        }

        foreach (var attribute in attributes)
        {
            if (attribute == "parent_id")
            {
                throw new ServiceException(
                    "parent_id must be changed through ItemService.Move",
                    "tree_use_move",
                    location);
            }

            if (attribute == "path")
            {
                throw new ServiceException(
                    "path is derived and cannot be set directly",
                    "tree_path_readonly",
                    location);
            }
        }
    }

    // ------------------------------------------------------------------ items

    public sealed record ItemRow(
        Guid Id,
        string? Path,
        Guid? ParentId,
        Guid? TypeId,
        DateTime? Created,
        DateTime? LastChange);

    public async Task<ItemRow?> GetItemAsync(Guid id, CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT id, path, parent_id, type_id, created, lastchange FROM items WHERE id = @id",
            connection);
        command.Parameters.AddWithValue("id", id);

        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        if (!await reader.ReadAsync(cancellationToken))
        {
            return null;
        }

        return new ItemRow(
            reader.GetGuid(0),
            reader.IsDBNull(1) ? null : reader.GetString(1),
            reader.IsDBNull(2) ? null : reader.GetGuid(2),
            reader.IsDBNull(3) ? null : reader.GetGuid(3),
            reader.IsDBNull(4) ? null : reader.GetDateTime(4),
            reader.IsDBNull(5) ? null : reader.GetDateTime(5));
    }

    /// <summary>
    /// Create an item, computing its materialized path from its parent.
    /// </summary>
    /// <remarks>
    /// A caller supplied <c>path</c> is ignored: the path is derived data and
    /// must not be forged.
    /// </remarks>
    public async Task<ItemRow> CreateItemAsync(
        Guid? id,
        Guid? typeId,
        Guid? parentId,
        CancellationToken cancellationToken = default)
    {
        var itemId = id ?? Guid.NewGuid();

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(cancellationToken);

        var path = await ComposePathAsync(connection, transaction, itemId, parentId, cancellationToken);

        await using (var command = new NpgsqlCommand(
            """
            INSERT INTO items (id, path, parent_id, type_id, created, lastchange)
            VALUES (@id, @path, @parent_id, @type_id, now(), now())
            """,
            connection,
            transaction))
        {
            command.Parameters.AddWithValue("id", itemId);
            command.Parameters.AddWithValue("path", path);
            command.Parameters.AddWithValue("parent_id", (object?)parentId ?? DBNull.Value);
            command.Parameters.AddWithValue("type_id", (object?)typeId ?? DBNull.Value);
            await command.ExecuteNonQueryAsync(cancellationToken);
        }

        await transaction.CommitAsync(cancellationToken);
        return new ItemRow(itemId, path, parentId, typeId, null, null);
    }

    private static async Task<string> ComposePathAsync(
        NpgsqlConnection connection,
        NpgsqlTransaction transaction,
        Guid itemId,
        Guid? parentId,
        CancellationToken cancellationToken)
    {
        if (parentId is null)
        {
            return itemId.ToString();
        }

        if (parentId == itemId)
        {
            throw new ServiceException(
                "an item cannot be its own parent",
                "tree_self_parent",
                "ItemService._composePath");
        }

        await using var command = new NpgsqlCommand(
            "SELECT path FROM items WHERE id = @id", connection, transaction);
        command.Parameters.AddWithValue("id", parentId.Value);
        var stored = await command.ExecuteScalarAsync(cancellationToken);

        if (stored is null or DBNull)
        {
            // Distinguish "no such parent" from "parent without a path": the
            // first is a reference error, the second is a broken tree.
            await using var exists = new NpgsqlCommand(
                "SELECT 1 FROM items WHERE id = @id", connection, transaction);
            exists.Parameters.AddWithValue("id", parentId.Value);
            if (await exists.ExecuteScalarAsync(cancellationToken) is null)
            {
                throw new ServiceException(
                    $"parent item '{parentId}' does not exist",
                    "reference_not_found",
                    "ItemService._composePath");
            }
        }

        var parentPath = stored as string ?? parentId.Value.ToString();
        return $"{parentPath}/{itemId}";
    }

    /// <summary>
    /// Move an item under another parent and rewrite the paths below it.
    /// </summary>
    /// <remarks>
    /// Cycles are refused: an item cannot become its own parent, nor be moved
    /// under its own descendant. The whole operation runs in one transaction.
    /// </remarks>
    public async Task<ItemRow> MoveAsync(
        Guid itemId,
        Guid? newParentId,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(cancellationToken);

        var item = await ReadForUpdateAsync(connection, transaction, itemId, cancellationToken)
            ?? throw new ServiceException(
                $"item '{itemId}' does not exist",
                "reference_not_found",
                "ItemService.Move");

        if (newParentId == itemId)
        {
            throw new ServiceException(
                "an item cannot be its own parent",
                "tree_self_parent",
                "ItemService.Move");
        }

        var oldPath = item.Path ?? itemId.ToString();
        string newPath;

        if (newParentId is null)
        {
            newPath = itemId.ToString();
        }
        else
        {
            var parent = await ReadForUpdateAsync(
                connection, transaction, newParentId.Value, cancellationToken)
                ?? throw new ServiceException(
                    $"parent item '{newParentId}' does not exist",
                    "reference_not_found",
                    "ItemService.Move");

            var parentPath = parent.Path ?? newParentId.Value.ToString();
            if (parentPath == oldPath || parentPath.StartsWith(oldPath + "/", StringComparison.Ordinal))
            {
                throw new ServiceException(
                    "an item cannot be moved under its own descendant",
                    "tree_cycle",
                    "ItemService.Move");
            }

            newPath = $"{parentPath}/{itemId}";
        }

        await using (var update = new NpgsqlCommand(
            "UPDATE items SET parent_id = @parent_id, path = @path, lastchange = now() WHERE id = @id",
            connection,
            transaction))
        {
            update.Parameters.AddWithValue("id", itemId);
            update.Parameters.AddWithValue("parent_id", (object?)newParentId ?? DBNull.Value);
            update.Parameters.AddWithValue("path", newPath);
            await update.ExecuteNonQueryAsync(cancellationToken);
        }

        // Rewrite every descendant path in one statement. `substring` keeps the
        // tail of the old path, so the shape below the moved node is preserved.
        await using (var descendants = new NpgsqlCommand(
            """
            UPDATE items
               SET path = @new_path || substring(path FROM @cut),
                   lastchange = now()
             WHERE path LIKE @prefix
            """,
            connection,
            transaction))
        {
            descendants.Parameters.AddWithValue("new_path", newPath);
            descendants.Parameters.AddWithValue("cut", oldPath.Length + 1);
            descendants.Parameters.AddWithValue("prefix", oldPath + "/%");
            await descendants.ExecuteNonQueryAsync(cancellationToken);
        }

        await transaction.CommitAsync(cancellationToken);
        return new ItemRow(itemId, newPath, newParentId, item.TypeId, item.Created, null);
    }

    private static async Task<ItemRow?> ReadForUpdateAsync(
        NpgsqlConnection connection,
        NpgsqlTransaction transaction,
        Guid id,
        CancellationToken cancellationToken)
    {
        await using var command = new NpgsqlCommand(
            """
            SELECT id, path, parent_id, type_id, created, lastchange
              FROM items WHERE id = @id FOR UPDATE
            """,
            connection,
            transaction);
        command.Parameters.AddWithValue("id", id);

        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        if (!await reader.ReadAsync(cancellationToken))
        {
            return null;
        }

        return new ItemRow(
            reader.GetGuid(0),
            reader.IsDBNull(1) ? null : reader.GetString(1),
            reader.IsDBNull(2) ? null : reader.GetGuid(2),
            reader.IsDBNull(3) ? null : reader.GetGuid(3),
            reader.IsDBNull(4) ? null : reader.GetDateTime(4),
            reader.IsDBNull(5) ? null : reader.GetDateTime(5));
    }

    /// <summary>
    /// Delete an item that nothing depends on.
    /// </summary>
    /// <remarks>
    /// Refused when the item still has children, roles, links, or when another
    /// item uses it as its type. A delete must never leave an orphaned
    /// authorization record behind.
    /// </remarks>
    public async Task DeleteSafelyAsync(Guid itemId, CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(cancellationToken);

        if (await ReadForUpdateAsync(connection, transaction, itemId, cancellationToken) is null)
        {
            throw new ServiceException(
                $"item '{itemId}' does not exist",
                "reference_not_found",
                "ItemService.DeleteSafely");
        }

        await EnsureNoDependentsAsync(connection, transaction, itemId, cancellationToken);

        // A type is a joined-table subclass: its row in `item_types` carries a
        // foreign key to `items`, so the item row cannot be deleted while the
        // type row exists. Deleting a type therefore means deleting both, in
        // this order. Without this a type could never be removed, and a repeated
        // benchmark run would accumulate them.
        await using (var deleteType = new NpgsqlCommand(
            "DELETE FROM item_types WHERE id = @id", connection, transaction))
        {
            deleteType.Parameters.AddWithValue("id", itemId);
            await deleteType.ExecuteNonQueryAsync(cancellationToken);
        }

        await using (var delete = new NpgsqlCommand(
            "DELETE FROM items WHERE id = @id", connection, transaction))
        {
            delete.Parameters.AddWithValue("id", itemId);
            await delete.ExecuteNonQueryAsync(cancellationToken);
        }

        await transaction.CommitAsync(cancellationToken);
    }

    private static async Task EnsureNoDependentsAsync(
        NpgsqlConnection connection,
        NpgsqlTransaction transaction,
        Guid itemId,
        CancellationToken cancellationToken)
    {
        var checks = new (string Sql, string Code, string Message)[]
        {
            ("SELECT 1 FROM items WHERE parent_id = @id LIMIT 1",
                "item_has_children", "item still has children"),
            ("SELECT 1 FROM roles WHERE item_id = @id LIMIT 1",
                "item_has_roles", "item still has roles assigned on it"),
            ("SELECT 1 FROM roles WHERE subject_id = @id LIMIT 1",
                "item_is_subject", "item still holds roles as a subject"),
            ("SELECT 1 FROM links WHERE item_id = @id OR container_id = @id LIMIT 1",
                "item_has_links", "item is still part of a link"),
            ("SELECT 1 FROM items WHERE type_id = @id LIMIT 1",
                "item_is_type", "item is still used as a type"),
        };

        foreach (var (sql, code, message) in checks)
        {
            await using var command = new NpgsqlCommand(sql, connection, transaction);
            command.Parameters.AddWithValue("id", itemId);
            if (await command.ExecuteScalarAsync(cancellationToken) is not null)
            {
                throw new ServiceException(message, code, "ItemService.DeleteSafely");
            }
        }
    }

    // ------------------------------------------------------------------- tree

    /// <summary>
    /// Identifiers of <paramref name="itemId"/> and all its ancestors, nearest
    /// first.
    /// </summary>
    /// <remarks>
    /// Read from the materialized <c>path</c>, so it is a single row lookup. The
    /// path is validated before it is trusted: a segment that is not a UUID, a
    /// path that does not end with the item itself, or a path with a repeated
    /// identifier all fall back to walking <c>parent_id</c>. A broken path must
    /// never widen the set of items whose roles count, because that would grant
    /// access.
    /// </remarks>
    public async Task<IReadOnlyList<Guid>> AncestorIdsAsync(
        Guid itemId,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        return await AncestorIdsAsync(connection, null, itemId, cancellationToken);
    }

    private static async Task<IReadOnlyList<Guid>> AncestorIdsAsync(
        NpgsqlConnection connection,
        NpgsqlTransaction? transaction,
        Guid itemId,
        CancellationToken cancellationToken)
    {
        await using var command = new NpgsqlCommand(
            "SELECT id, path, parent_id FROM items WHERE id = @id", connection, transaction);
        command.Parameters.AddWithValue("id", itemId);

        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        if (!await reader.ReadAsync(cancellationToken))
        {
            return Array.Empty<Guid>();
        }

        var storedId = reader.GetGuid(0);
        var storedPath = reader.IsDBNull(1) ? null : reader.GetString(1);
        var storedParentId = reader.IsDBNull(2) ? (Guid?)null : reader.GetGuid(2);
        await reader.DisposeAsync();

        var parsed = ParsePath(storedPath, storedId);
        if (parsed is not null)
        {
            return parsed;
        }

        return await WalkAncestorsAsync(
            connection, transaction, storedId, storedParentId, cancellationToken);
    }

    /// <summary>
    /// Parse a materialized path, or <c>null</c> when it cannot be trusted.
    /// </summary>
    public static IReadOnlyList<Guid>? ParsePath(string? path, Guid itemId)
    {
        if (string.IsNullOrEmpty(path))
        {
            return null;
        }

        var parts = path.Split('/');
        var ids = new List<Guid>(parts.Length);
        foreach (var part in parts)
        {
            if (!Guid.TryParse(part, out var parsed))
            {
                return null;
            }

            ids.Add(parsed);
        }

        // The path must end with the item itself, otherwise it describes a
        // different row and cannot be used.
        if (ids[^1] != itemId)
        {
            return null;
        }

        // No duplicates: a repeated identifier means a cycle in the path.
        if (ids.Distinct().Count() != ids.Count)
        {
            return null;
        }

        return ids;
    }

    private static async Task<IReadOnlyList<Guid>> WalkAncestorsAsync(
        NpgsqlConnection connection,
        NpgsqlTransaction? transaction,
        Guid itemId,
        Guid? parentId,
        CancellationToken cancellationToken)
    {
        var result = new List<Guid> { itemId };
        var seen = new HashSet<Guid> { itemId };
        var current = parentId;

        while (current is not null && seen.Add(current.Value))
        {
            result.Add(current.Value);

            await using var command = new NpgsqlCommand(
                "SELECT parent_id FROM items WHERE id = @id", connection, transaction);
            command.Parameters.AddWithValue("id", current.Value);
            var next = await command.ExecuteScalarAsync(cancellationToken);
            current = next is null or DBNull ? null : (Guid)next;
        }

        return result;
    }

    /// <summary>
    /// Ancestors of <paramref name="itemId"/> plus ancestors of every valid
    /// container.
    /// </summary>
    /// <remarks>
    /// Only links valid at <paramref name="now"/> count. An expired link removes
    /// the path, it does not touch the role: roles and links are independent.
    /// <c>Link</c> is crossed at most once and only for the item itself.
    /// </remarks>
    public async Task<IReadOnlyList<Guid>> AncestorIdsOfContainersAsync(
        Guid itemId,
        DateTime now,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);

        var result = new List<Guid>(await AncestorIdsAsync(connection, null, itemId, cancellationToken));

        var containers = new List<Guid>();
        await using (var command = new NpgsqlCommand(
            """
            SELECT container_id FROM links
             WHERE item_id = @id
               AND (startdate IS NULL OR startdate <= @now)
               AND (enddate   IS NULL OR enddate   >= @now)
            """,
            connection))
        {
            command.Parameters.AddWithValue("id", itemId);
            command.Parameters.AddWithValue("now", now);
            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                if (!reader.IsDBNull(0))
                {
                    containers.Add(reader.GetGuid(0));
                }
            }
        }

        foreach (var containerId in containers)
        {
            foreach (var ancestorId in await AncestorIdsAsync(connection, null, containerId, cancellationToken))
            {
                if (!result.Contains(ancestorId))
                {
                    result.Add(ancestorId);
                }
            }
        }

        return result;
    }

    // ------------------------------------------------------------- topology

    /// <summary>
    /// Report items whose materialized path does not match <c>parent_id</c>.
    /// </summary>
    /// <remarks>
    /// An empty list means the tree is consistent. The service refuses to start
    /// when this returns anything, because the authorization queries read
    /// <c>path</c> and a stale path would make the forward and reverse lookups
    /// disagree.
    /// </remarks>
    public async Task<IReadOnlyList<TopologyProblem>> CheckPathsAsync(
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);

        var items = new Dictionary<Guid, (Guid Id, Guid? ParentId, string? Path)>();
        await using (var command = new NpgsqlCommand(
            "SELECT id, parent_id, path FROM items", connection))
        {
            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                var id = reader.GetGuid(0);
                items[id] = (
                    id,
                    reader.IsDBNull(1) ? null : reader.GetGuid(1),
                    reader.IsDBNull(2) ? null : reader.GetString(2));
            }
        }

        var problems = new List<TopologyProblem>();
        foreach (var item in items.Values)
        {
            var expected = ExpectedPath(items, item);
            if (expected is null)
            {
                problems.Add(new TopologyProblem(
                    item.Id, item.Path, null, "cycle or missing ancestor"));
                continue;
            }

            if (item.Path != expected)
            {
                problems.Add(new TopologyProblem(
                    item.Id, item.Path, expected, "path does not match parent_id"));
            }
        }

        return problems;
    }

    private static string? ExpectedPath(
        IReadOnlyDictionary<Guid, (Guid Id, Guid? ParentId, string? Path)> items,
        (Guid Id, Guid? ParentId, string? Path) item)
    {
        var parts = new List<string>();
        var seen = new HashSet<Guid>();
        (Guid Id, Guid? ParentId, string? Path)? current = item;

        while (current is not null)
        {
            if (!seen.Add(current.Value.Id))
            {
                return null;
            }

            parts.Add(current.Value.Id.ToString());

            if (current.Value.ParentId is null)
            {
                break;
            }

            current = items.TryGetValue(current.Value.ParentId.Value, out var parent)
                ? parent
                : null;

            if (current is null)
            {
                return null;
            }
        }

        parts.Reverse();
        return string.Join("/", parts);
    }

    /// <summary>
    /// Recompute every materialized path from <c>parent_id</c>.
    /// </summary>
    /// <remarks>
    /// Intended for historical data written before paths were guaranteed. It
    /// walks the tree from the roots down, so a broken path is replaced by a
    /// correct one. Cycles are detected and reported instead of being followed.
    /// </remarks>
    public async Task<(int Repaired, IReadOnlyList<Guid> Cycles, IReadOnlyList<Guid> Orphans)>
        RepairPathsAsync(CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var transaction = await connection.BeginTransactionAsync(cancellationToken);

        var items = new Dictionary<Guid, (Guid Id, Guid? ParentId, string? Path)>();
        await using (var command = new NpgsqlCommand(
            "SELECT id, parent_id, path FROM items", connection, transaction))
        {
            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                var id = reader.GetGuid(0);
                items[id] = (
                    id,
                    reader.IsDBNull(1) ? null : reader.GetGuid(1),
                    reader.IsDBNull(2) ? null : reader.GetString(2));
            }
        }

        var children = new Dictionary<Guid, List<(Guid Id, Guid? ParentId, string? Path)>>();
        var roots = new List<(Guid Id, Guid? ParentId, string? Path)>();
        foreach (var item in items.Values)
        {
            if (item.ParentId is null || !items.ContainsKey(item.ParentId.Value))
            {
                roots.Add(item);
            }
            else
            {
                if (!children.TryGetValue(item.ParentId.Value, out var list))
                {
                    list = new List<(Guid, Guid?, string?)>();
                    children[item.ParentId.Value] = list;
                }

                list.Add(item);
            }
        }

        var repaired = 0;
        var cycles = new List<Guid>();
        var visited = new HashSet<Guid>();
        var stack = new Stack<((Guid Id, Guid? ParentId, string? Path) Item, string Path)>();
        foreach (var root in roots)
        {
            stack.Push((root, root.Id.ToString()));
        }

        while (stack.Count > 0)
        {
            var (item, path) = stack.Pop();
            if (!visited.Add(item.Id))
            {
                cycles.Add(item.Id);
                continue;
            }

            if (item.Path != path)
            {
                await using var update = new NpgsqlCommand(
                    "UPDATE items SET path = @path WHERE id = @id", connection, transaction);
                update.Parameters.AddWithValue("path", path);
                update.Parameters.AddWithValue("id", item.Id);
                await update.ExecuteNonQueryAsync(cancellationToken);
                repaired++;
            }

            if (children.TryGetValue(item.Id, out var list))
            {
                foreach (var child in list)
                {
                    stack.Push((child, $"{path}/{child.Id}"));
                }
            }
        }

        var orphans = items.Keys.Where(id => !visited.Contains(id)).ToList();
        await transaction.CommitAsync(cancellationToken);

        return (repaired, cycles, orphans);
    }

    // -------------------------------------------------------------- children

    public async Task<IReadOnlyList<ItemRow>> ChildrenAsync(
        Guid itemId,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            SELECT id, path, parent_id, type_id, created, lastchange
              FROM items WHERE parent_id = @id ORDER BY id
            """,
            connection);
        command.Parameters.AddWithValue("id", itemId);

        var result = new List<ItemRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(new ItemRow(
                reader.GetGuid(0),
                reader.IsDBNull(1) ? null : reader.GetString(1),
                reader.IsDBNull(2) ? null : reader.GetGuid(2),
                reader.IsDBNull(3) ? null : reader.GetGuid(3),
                reader.IsDBNull(4) ? null : reader.GetDateTime(4),
                reader.IsDBNull(5) ? null : reader.GetDateTime(5)));
        }

        return result;
    }
}
