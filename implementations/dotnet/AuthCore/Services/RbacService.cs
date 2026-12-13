using AuthCore.Data;
using AuthCore.Domain;
using Npgsql;

namespace AuthCore.Services;

/// <summary>
/// Roles, role types, operations and the permissions they grant.
/// </summary>
/// <remarks>
/// <para>
/// The source of truth is the <c>roles</c> table joined with
/// <c>role_types</c> and, through <c>role_type_operations</c>, with
/// <c>operations</c>. The authorization system represents one logical set of
/// effective permissions:
/// </para>
/// <code>EffectivePermissions(subject_id, item_id, operation_name)</code>
/// <para>
/// It is not materialized. Every public method is a different query over that
/// same set, and all of them go through <see cref="EffectiveRowsAsync"/>, so
/// they cannot drift apart.
/// </para>
/// <para>
/// Scopes: <c>DIRECT</c> is the item itself; <c>ANCESTORS</c> adds its
/// ancestors; <c>CONTAINERS</c> adds the containers the item is directly linked
/// into and their ancestors. <c>Link</c> is crossed at most once, only for the
/// original item, and a permission obtained through a link is not propagated to
/// descendants of the member.
/// </para>
/// </remarks>
public sealed class RbacService
{
    private readonly Database _database;
    private readonly ItemService _items;

    public RbacService(Database database, ItemService items)
    {
        _database = database;
        _items = items;
    }

    /// <summary>
    /// Reference time of one authorization query.
    /// </summary>
    /// <remarks>
    /// Every method takes <c>now</c> once and passes it down, so two parts of
    /// the same query never disagree about what "valid" means. Timestamps are
    /// stored without a time zone and are always UTC.
    /// </remarks>
    public static DateTime Now() => DateTime.UtcNow;

    // --------------------------------------------------------------- writing

    public async Task<Guid> CreateRoleAsync(
        Guid itemId,
        Guid subjectId,
        Guid roleTypeId,
        bool? deputy,
        DateTime? startDate,
        DateTime? endDate,
        CancellationToken cancellationToken = default)
    {
        await EnsureItemExistsAsync(itemId, "role.item_id", cancellationToken);
        await EnsureItemExistsAsync(subjectId, "role.subject_id", cancellationToken);
        await EnsureRoleTypeExistsAsync(roleTypeId, cancellationToken);

        if (startDate is not null && endDate is not null && startDate > endDate)
        {
            throw new ServiceException(
                "startdate must not be after enddate",
                "role_invalid_window",
                "RBACService.CreateRole");
        }

        var roleId = Guid.NewGuid();
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            INSERT INTO roles (id, item_id, subject_id, roletype_id, deputy,
                               startdate, enddate, created, lastchange)
            VALUES (@id, @item_id, @subject_id, @roletype_id, @deputy,
                    @startdate, @enddate, now(), now())
            """,
            connection);
        command.Parameters.AddWithValue("id", roleId);
        command.Parameters.AddWithValue("item_id", itemId);
        command.Parameters.AddWithValue("subject_id", subjectId);
        command.Parameters.AddWithValue("roletype_id", roleTypeId);
        command.Parameters.AddWithValue("deputy", (object?)deputy ?? DBNull.Value);
        command.Parameters.AddWithValue("startdate", (object?)startDate ?? DBNull.Value);
        command.Parameters.AddWithValue("enddate", (object?)endDate ?? DBNull.Value);
        await command.ExecuteNonQueryAsync(cancellationToken);

        return roleId;
    }

    public async Task<Guid> CreateRoleTypeAsync(
        Guid? id,
        string name,
        Guid? parentId,
        CancellationToken cancellationToken = default)
    {
        if (parentId is not null)
        {
            await EnsureRoleTypeExistsAsync(parentId.Value, cancellationToken);
        }

        var roleTypeId = id ?? Guid.NewGuid();
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            INSERT INTO role_types (id, name, parent_id, path, created, lastchange)
            VALUES (@id, @name, @parent_id, @path, now(), now())
            """,
            connection);
        command.Parameters.AddWithValue("id", roleTypeId);
        command.Parameters.AddWithValue("name", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)name ?? DBNull.Value);
        command.Parameters.AddWithValue("parent_id", (object?)parentId ?? DBNull.Value);
        command.Parameters.AddWithValue("path", roleTypeId.ToString());
        await command.ExecuteNonQueryAsync(cancellationToken);

        return roleTypeId;
    }

    public async Task CreateOperationAsync(
        string name,
        string? description,
        CancellationToken cancellationToken = default)
    {
        if (await OperationExistsAsync(name, cancellationToken))
        {
            throw new ServiceException(
                $"operation '{name}' already exists",
                "operation_duplicate",
                "RBACService.CreateOperation");
        }

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "INSERT INTO operations (name, description) VALUES (@name, @description)",
            connection);
        command.Parameters.AddWithValue("name", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)name ?? DBNull.Value);
        command.Parameters.AddWithValue("description", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)description ?? DBNull.Value);
        await command.ExecuteNonQueryAsync(cancellationToken);
    }

    public async Task AssignOperationAsync(
        Guid roleTypeId,
        string operationName,
        CancellationToken cancellationToken = default)
    {
        await EnsureRoleTypeExistsAsync(roleTypeId, cancellationToken);
        if (!await OperationExistsAsync(operationName, cancellationToken))
        {
            throw new ServiceException(
                $"operation '{operationName}' does not exist",
                "operation_not_found",
                "RBACService.AssignOperation");
        }

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using (var exists = new NpgsqlCommand(
            """
            SELECT 1 FROM role_type_operations
             WHERE role_type_id = @role_type_id AND operation_name = @operation_name
            """,
            connection))
        {
            exists.Parameters.AddWithValue("role_type_id", roleTypeId);
            exists.Parameters.AddWithValue("operation_name", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)operationName ?? DBNull.Value);
            if (await exists.ExecuteScalarAsync(cancellationToken) is not null)
            {
                throw new ServiceException(
                    "operation is already assigned to the role type",
                    "role_type_operation_duplicate",
                    "RBACService.AssignOperation");
            }
        }

        await using var command = new NpgsqlCommand(
            """
            INSERT INTO role_type_operations (role_type_id, operation_name)
            VALUES (@role_type_id, @operation_name)
            """,
            connection);
        command.Parameters.AddWithValue("role_type_id", roleTypeId);
        command.Parameters.AddWithValue("operation_name", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)operationName ?? DBNull.Value);
        await command.ExecuteNonQueryAsync(cancellationToken);
    }

    public async Task UnassignOperationAsync(
        Guid roleTypeId,
        string operationName,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            DELETE FROM role_type_operations
             WHERE role_type_id = @role_type_id AND operation_name = @operation_name
            """,
            connection);
        command.Parameters.AddWithValue("role_type_id", roleTypeId);
        command.Parameters.AddWithValue("operation_name", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)operationName ?? DBNull.Value);
        var affected = await command.ExecuteNonQueryAsync(cancellationToken);

        if (affected == 0)
        {
            throw new ServiceException(
                "operation is not assigned to the role type",
                "role_type_operation_not_found",
                "RBACService.UnassignOperation");
        }
    }

    public async Task RevokeRoleAsync(Guid roleId, CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "DELETE FROM roles WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", roleId);
        var affected = await command.ExecuteNonQueryAsync(cancellationToken);

        if (affected == 0)
        {
            throw new ServiceException(
                $"role '{roleId}' does not exist",
                "role_not_found",
                "RBACService.RevokeRole");
        }
    }

    public async Task<RoleRow> SetRoleValidityAsync(
        Guid roleId,
        DateTime? startDate,
        DateTime? endDate,
        CancellationToken cancellationToken = default)
    {
        if (startDate is not null && endDate is not null && startDate > endDate)
        {
            throw new ServiceException(
                "startdate must not be after enddate",
                "role_invalid_window",
                "RBACService.SetRoleValidity");
        }

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            UPDATE roles SET startdate = @startdate, enddate = @enddate, lastchange = now()
             WHERE id = @id
            RETURNING id, item_id, subject_id, roletype_id, deputy, startdate, enddate
            """,
            connection);
        command.Parameters.AddWithValue("id", roleId);
        command.Parameters.AddWithValue("startdate", (object?)startDate ?? DBNull.Value);
        command.Parameters.AddWithValue("enddate", (object?)endDate ?? DBNull.Value);

        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        if (!await reader.ReadAsync(cancellationToken))
        {
            throw new ServiceException(
                $"role '{roleId}' does not exist",
                "role_not_found",
                "RBACService.SetRoleValidity");
        }

        return new RoleRow(
            reader.GetGuid(0),
            reader.GetGuid(1),
            reader.GetGuid(2),
            reader.GetGuid(3),
            reader.IsDBNull(4) ? null : reader.GetBoolean(4),
            reader.IsDBNull(5) ? null : reader.GetDateTime(5),
            reader.IsDBNull(6) ? null : reader.GetDateTime(6));
    }

    // ------------------------------------------------------- reference checks

    private async Task EnsureItemExistsAsync(
        Guid? itemId,
        string label,
        CancellationToken cancellationToken)
    {
        if (itemId is null)
        {
            throw new ServiceException(
                $"{label} is required", "reference_missing", "RBACService._EnsureItemExists");
        }

        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT 1 FROM items WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", itemId.Value);
        if (await command.ExecuteScalarAsync(cancellationToken) is null)
        {
            throw new ServiceException(
                $"{label} '{itemId}' does not exist",
                "reference_not_found",
                "RBACService._EnsureItemExists");
        }
    }

    private async Task EnsureRoleTypeExistsAsync(Guid roleTypeId, CancellationToken cancellationToken)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT 1 FROM role_types WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", roleTypeId);
        if (await command.ExecuteScalarAsync(cancellationToken) is null)
        {
            throw new ServiceException(
                $"role type '{roleTypeId}' does not exist",
                "reference_not_found",
                "RBACService._EnsureRoleTypeExists");
        }
    }

    private async Task<bool> OperationExistsAsync(string name, CancellationToken cancellationToken)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT 1 FROM operations WHERE name = @name", connection);
        command.Parameters.AddWithValue("name", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)name ?? DBNull.Value);
        return await command.ExecuteScalarAsync(cancellationToken) is not null;
    }

    // --------------------------------------------------------------- reading

    public sealed record RoleRow(
        Guid Id,
        Guid ItemId,
        Guid SubjectId,
        Guid RoleTypeId,
        bool? Deputy,
        DateTime? StartDate,
        DateTime? EndDate);

    public async Task<IReadOnlyList<RoleRow>> RolesOnItemAsync(
        Guid itemId,
        CancellationToken cancellationToken = default)
    {
        return await ReadRolesAsync("item_id = @id", itemId, cancellationToken);
    }

    public async Task<IReadOnlyList<RoleRow>> RolesOfSubjectAsync(
        Guid subjectId,
        CancellationToken cancellationToken = default)
    {
        return await ReadRolesAsync("subject_id = @id", subjectId, cancellationToken);
    }

    private async Task<IReadOnlyList<RoleRow>> ReadRolesAsync(
        string where,
        Guid id,
        CancellationToken cancellationToken)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            $"""
            SELECT id, item_id, subject_id, roletype_id, deputy, startdate, enddate
              FROM roles WHERE {where} ORDER BY id
            """,
            connection);
        command.Parameters.AddWithValue("id", id);

        var result = new List<RoleRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(new RoleRow(
                reader.GetGuid(0),
                reader.GetGuid(1),
                reader.GetGuid(2),
                reader.GetGuid(3),
                reader.IsDBNull(4) ? null : reader.GetBoolean(4),
                reader.IsDBNull(5) ? null : reader.GetDateTime(5),
                reader.IsDBNull(6) ? null : reader.GetDateTime(6)));
        }

        return result;
    }

    public async Task<IReadOnlyList<string>> OperationNamesOfAsync(
        Guid roleTypeId,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            """
            SELECT operation_name FROM role_type_operations
             WHERE role_type_id = @id ORDER BY operation_name
            """,
            connection);
        command.Parameters.AddWithValue("id", roleTypeId);

        var result = new List<string>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(reader.GetString(0));
        }

        return result;
    }

    public sealed record OperationRow(string Name, string? Description);

    public async Task<IReadOnlyList<OperationRow>> AllOperationsAsync(
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT name, description FROM operations ORDER BY name", connection);

        var result = new List<OperationRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(new OperationRow(
                reader.GetString(0),
                reader.IsDBNull(1) ? null : reader.GetString(1)));
        }

        return result;
    }

    public async Task<OperationRow?> OperationByNameAsync(
        string name,
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT name, description FROM operations WHERE name = @name", connection);
        command.Parameters.AddWithValue("name", NpgsqlTypes.NpgsqlDbType.Varchar, (object?)name ?? DBNull.Value);

        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        if (!await reader.ReadAsync(cancellationToken))
        {
            return null;
        }

        return new OperationRow(
            reader.GetString(0),
            reader.IsDBNull(1) ? null : reader.GetString(1));
    }

    public sealed record RoleTypeRow(Guid Id, string? Name, Guid? ParentId);

    public async Task<IReadOnlyList<RoleTypeRow>> AllRoleTypesAsync(
        CancellationToken cancellationToken = default)
    {
        await using var connection = await _database.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand(
            "SELECT id, name, parent_id FROM role_types ORDER BY name", connection);

        var result = new List<RoleTypeRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(new RoleTypeRow(
                reader.GetGuid(0),
                reader.IsDBNull(1) ? null : reader.GetString(1),
                reader.IsDBNull(2) ? null : reader.GetGuid(2)));
        }

        return result;
    }

    // ------------------------------------------------- effective permissions

    /// <summary>
    /// Base query over valid roles joined with their operations.
    /// </summary>
    /// <remarks>
    /// The join, the validity rule and the subject existence rule live here
    /// once, so no caller can forget one of them. Each caller adds its own
    /// filters and can be optimized separately.
    /// </remarks>
    private const string RoleOperationSql =
        """
        SELECT r.id, r.item_id, r.subject_id, r.roletype_id, o.name
          FROM roles r
          JOIN role_type_operations rto ON rto.role_type_id = r.roletype_id
          JOIN operations o ON o.name = rto.operation_name
         WHERE (r.startdate IS NULL OR r.startdate <= @now)
           AND (r.enddate   IS NULL OR r.enddate   >= @now)
           AND EXISTS (SELECT 1 FROM items i WHERE i.id = r.subject_id)
        """;

    public sealed record EffectiveRow(Guid RoleId, Guid ItemId, Guid SubjectId, Guid RoleTypeId, string Operation);

    /// <summary>
    /// Valid roles on <paramref name="itemIds"/> with their operation.
    /// </summary>
    /// <remarks>
    /// Every public method funnels through here, so the definition of an
    /// effective permission exists exactly once. A role whose <c>subject_id</c>
    /// does not exist as an item grants nothing; the database enforces that with
    /// a foreign key, and the query repeats it so a damaged schema cannot open a
    /// hole.
    /// </remarks>
    private async Task<IReadOnlyList<EffectiveRow>> EffectiveRowsAsync(
        NpgsqlConnection connection,
        IReadOnlyCollection<Guid> itemIds,
        DateTime now,
        IReadOnlyCollection<Guid>? subjectIds = null,
        IReadOnlyCollection<string>? operationNames = null,
        CancellationToken cancellationToken = default)
    {
        if (itemIds.Count == 0)
        {
            return Array.Empty<EffectiveRow>();
        }

        if (subjectIds is { Count: 0 } || operationNames is { Count: 0 })
        {
            return Array.Empty<EffectiveRow>();
        }

        var sql = RoleOperationSql + " AND r.item_id = ANY(@item_ids)";
        if (subjectIds is not null)
        {
            sql += " AND r.subject_id = ANY(@subject_ids)";
        }

        if (operationNames is not null)
        {
            sql += " AND o.name = ANY(@operation_names)";
        }

        await using var command = new NpgsqlCommand(sql, connection);
        command.Parameters.AddWithValue("now", now);
        command.Parameters.AddWithValue("item_ids", itemIds.ToArray());
        if (subjectIds is not null)
        {
            command.Parameters.AddWithValue("subject_ids", subjectIds.ToArray());
        }

        if (operationNames is not null)
        {
            command.Parameters.AddWithValue("operation_names", operationNames.ToArray());
        }

        var result = new List<EffectiveRow>();
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            result.Add(new EffectiveRow(
                reader.GetGuid(0),
                reader.GetGuid(1),
                reader.GetGuid(2),
                reader.GetGuid(3),
                reader.GetString(4)));
        }

        return result;
    }

    /// <summary>Items whose roles count for <paramref name="itemId"/> at <paramref name="scope"/>.</summary>
    private async Task<IReadOnlyList<Guid>> AuthorizationItemIdsAsync(
        Guid itemId,
        PermissionScope scope,
        DateTime now,
        CancellationToken cancellationToken)
    {
        switch (scope)
        {
            case PermissionScope.Direct:
                return new[] { itemId };
            case PermissionScope.Ancestors:
                return await _items.AncestorIdsAsync(itemId, cancellationToken);
            case PermissionScope.Containers:
                return await _items.AncestorIdsOfContainersAsync(itemId, now, cancellationToken);
            default:
                throw new ServiceException(
                    $"unknown permission scope '{scope}'",
                    "permission_scope_unknown",
                    "RBACService._AuthorizationItemIds");
        }
    }

    /// <summary>
    /// Map each requested item to the identifiers its lookup covers.
    /// </summary>
    /// <remarks>
    /// Set based: the paths of all requested items are read in one query, the
    /// valid links of all of them in another, and the container paths in a
    /// third. The number of statements does not grow with the number of items.
    /// </remarks>
    private async Task<Dictionary<Guid, List<Guid>>> AuthorizationItemIdsManyAsync(
        NpgsqlConnection connection,
        IReadOnlyCollection<Guid> itemIds,
        PermissionScope scope,
        DateTime now,
        CancellationToken cancellationToken)
    {
        var result = new Dictionary<Guid, List<Guid>>();
        if (itemIds.Count == 0)
        {
            return result;
        }

        if (scope == PermissionScope.Direct)
        {
            foreach (var itemId in itemIds)
            {
                result[itemId] = new List<Guid> { itemId };
            }

            return result;
        }

        // 1) paths of the requested items, one query. A path is trusted only
        //    when it parses and ends with the item itself; otherwise the tree is
        //    walked through parent_id.
        var paths = new Dictionary<Guid, string?>();
        await using (var command = new NpgsqlCommand(
            "SELECT id, path FROM items WHERE id = ANY(@ids)", connection))
        {
            command.Parameters.AddWithValue("ids", itemIds.ToArray());
            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                paths[reader.GetGuid(0)] = reader.IsDBNull(1) ? null : reader.GetString(1);
            }
        }

        foreach (var itemId in itemIds)
        {
            var parsed = ItemService.ParsePath(paths.GetValueOrDefault(itemId), itemId);
            result[itemId] = parsed is not null
                ? parsed.ToList()
                : (await _items.AncestorIdsAsync(itemId, cancellationToken)).ToList();
        }

        if (scope == PermissionScope.Ancestors)
        {
            return result;
        }

        // 2) valid links whose content is one of the requested items, one query
        var containersByItem = new Dictionary<Guid, List<Guid>>();
        var allContainers = new List<Guid>();
        await using (var command = new NpgsqlCommand(
            """
            SELECT item_id, container_id FROM links
             WHERE item_id = ANY(@ids)
               AND (startdate IS NULL OR startdate <= @now)
               AND (enddate   IS NULL OR enddate   >= @now)
            """,
            connection))
        {
            command.Parameters.AddWithValue("ids", itemIds.ToArray());
            command.Parameters.AddWithValue("now", now);
            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                if (reader.IsDBNull(1))
                {
                    continue;
                }

                var itemId = reader.GetGuid(0);
                var containerId = reader.GetGuid(1);
                if (!containersByItem.TryGetValue(itemId, out var list))
                {
                    list = new List<Guid>();
                    containersByItem[itemId] = list;
                }

                list.Add(containerId);
                if (!allContainers.Contains(containerId))
                {
                    allContainers.Add(containerId);
                }
            }
        }

        if (allContainers.Count == 0)
        {
            return result;
        }

        // 3) paths of the containers, one query
        var containerPaths = new Dictionary<Guid, string?>();
        await using (var command = new NpgsqlCommand(
            "SELECT id, path FROM items WHERE id = ANY(@ids)", connection))
        {
            command.Parameters.AddWithValue("ids", allContainers.ToArray());
            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                containerPaths[reader.GetGuid(0)] = reader.IsDBNull(1) ? null : reader.GetString(1);
            }
        }

        foreach (var (itemId, containerIds) in containersByItem)
        {
            var covered = result[itemId];
            foreach (var containerId in containerIds)
            {
                var path = containerPaths.GetValueOrDefault(containerId);
                if (!string.IsNullOrEmpty(path))
                {
                    foreach (var part in path.Split('/'))
                    {
                        if (Guid.TryParse(part, out var ancestorId) && !covered.Contains(ancestorId))
                        {
                            covered.Add(ancestorId);
                        }
                    }
                }
                else if (!covered.Contains(containerId))
                {
                    covered.Add(containerId);
                }
            }
        }

        return result;
    }

    // ----------------------------------------------------------- permissions

    /// <summary>
    /// Every operation granted on <paramref name="itemId"/>, with the roles
    /// behind it.
    /// </summary>
    public async Task<IReadOnlyList<OperationGrant>> OperationsForItemAsync(
        Guid itemId,
        CancellationToken cancellationToken = default)
    {
        var now = Now();
        await using var connection = await _database.OpenAsync(cancellationToken);
        var rows = await EffectiveRowsAsync(connection, new[] { itemId }, now, cancellationToken: cancellationToken);

        return rows
            .GroupBy(row => row.Operation)
            .OrderBy(group => group.Key, StringComparer.Ordinal)
            .Select(group => new OperationGrant(
                group.Key,
                group.Select(row => row.RoleId).Distinct().OrderBy(id => id).ToList(),
                group.Select(row => row.RoleTypeId).Distinct().OrderBy(id => id).ToList(),
                group.Select(row => row.SubjectId).Distinct().OrderBy(id => id).ToList(),
                group.Select(row => row.ItemId).Distinct().OrderBy(id => id).ToList()))
            .ToList();
    }

    /// <summary>
    /// Whether <paramref name="operationName"/> is granted on
    /// <paramref name="itemId"/> at <paramref name="scope"/>.
    /// </summary>
    /// <remarks>
    /// This is a <b>search</b> over the permission set, not an authorization
    /// decision: <paramref name="subjectId"/> is optional and, when omitted, the
    /// answer is "granted to anyone". Use <see cref="AuthorizeAsync"/> when the
    /// question is about one concrete subject.
    /// </remarks>
    public async Task<bool> IsGrantedAsync(
        Guid itemId,
        string operationName,
        PermissionScope scope = PermissionScope.Direct,
        Guid? subjectId = null,
        CancellationToken cancellationToken = default)
    {
        var now = Now();
        var itemIds = await AuthorizationItemIdsAsync(itemId, scope, now, cancellationToken);

        await using var connection = await _database.OpenAsync(cancellationToken);
        var rows = await EffectiveRowsAsync(
            connection,
            itemIds,
            now,
            subjectId is null ? null : new[] { subjectId.Value },
            new[] { operationName },
            cancellationToken);

        return rows.Count > 0;
    }

    /// <summary>
    /// Operations granted on <paramref name="itemId"/> to the roles held by
    /// <paramref name="subjectId"/>.
    /// </summary>
    /// <remarks>
    /// Orientation is always <c>subject -&gt; operation -&gt; item</c>: the
    /// subject is the actor, the item is the object acted upon.
    /// </remarks>
    public async Task<IReadOnlySet<string>> OperationsForSubjectOnItemAsync(
        Guid itemId,
        Guid subjectId,
        PermissionScope scope = PermissionScope.Direct,
        CancellationToken cancellationToken = default)
    {
        var now = Now();
        var itemIds = await AuthorizationItemIdsAsync(itemId, scope, now, cancellationToken);

        await using var connection = await _database.OpenAsync(cancellationToken);
        var rows = await EffectiveRowsAsync(
            connection, itemIds, now, new[] { subjectId }, null, cancellationToken);

        return rows.Select(row => row.Operation).ToHashSet(StringComparer.Ordinal);
    }

    // ------------------------------------------------------ search directions

    /// <summary>
    /// Subjects that hold a role on <paramref name="itemId"/>, with their
    /// operations.
    /// </summary>
    public async Task<IReadOnlyList<SubjectGrant>> SubjectsOnItemAsync(
        Guid itemId,
        Guid? subjectTypeId = null,
        PermissionScope scope = PermissionScope.Direct,
        IReadOnlyCollection<string>? operationNames = null,
        CancellationToken cancellationToken = default)
    {
        var now = Now();
        var itemIds = await AuthorizationItemIdsAsync(itemId, scope, now, cancellationToken);

        await using var connection = await _database.OpenAsync(cancellationToken);
        var rows = await EffectiveRowsAsync(
            connection, itemIds, now, null, operationNames, cancellationToken);

        var grouped = new Dictionary<Guid, HashSet<string>>();
        foreach (var row in rows)
        {
            if (!grouped.TryGetValue(row.SubjectId, out var operations))
            {
                operations = new HashSet<string>(StringComparer.Ordinal);
                grouped[row.SubjectId] = operations;
            }

            operations.Add(row.Operation);
        }

        if (subjectTypeId is not null)
        {
            grouped = await FilterSubjectsByTypeAsync(connection, grouped, subjectTypeId.Value, cancellationToken);
        }

        return grouped
            .OrderBy(pair => pair.Key)
            .Select(pair => new SubjectGrant(
                pair.Key,
                pair.Value.OrderBy(name => name, StringComparer.Ordinal).ToList()))
            .ToList();
    }

    private static async Task<Dictionary<Guid, HashSet<string>>> FilterSubjectsByTypeAsync(
        NpgsqlConnection connection,
        Dictionary<Guid, HashSet<string>> grouped,
        Guid subjectTypeId,
        CancellationToken cancellationToken)
    {
        if (grouped.Count == 0)
        {
            return new Dictionary<Guid, HashSet<string>>();
        }

        var allowed = new HashSet<Guid>();
        await using var command = new NpgsqlCommand(
            "SELECT id FROM items WHERE id = ANY(@ids) AND type_id = @type_id", connection);
        command.Parameters.AddWithValue("ids", grouped.Keys.ToArray());
        command.Parameters.AddWithValue("type_id", subjectTypeId);
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            allowed.Add(reader.GetGuid(0));
        }

        return grouped
            .Where(pair => allowed.Contains(pair.Key))
            .ToDictionary(pair => pair.Key, pair => pair.Value);
    }

    /// <summary>
    /// Items <paramref name="subjectId"/> holds a role on, with the operations
    /// granted.
    /// </summary>
    /// <remarks>
    /// The order of operations matters and is fixed: find the valid roles of the
    /// subject, find the operations those roles provide, derive the set of items
    /// according to <paramref name="scope"/>, apply the type filter to the
    /// resulting items, drop duplicates. Filtering by type before the derivation
    /// would lose permissions granted on an item of a different type than the
    /// requested result type.
    /// </remarks>
    public async Task<IReadOnlyList<ItemGrant>> ItemsOfSubjectAsync(
        Guid subjectId,
        Guid? itemTypeId = null,
        PermissionScope scope = PermissionScope.Direct,
        IReadOnlyCollection<string>? operationNames = null,
        CancellationToken cancellationToken = default)
    {
        var now = Now();
        await using var connection = await _database.OpenAsync(cancellationToken);

        var sql = RoleOperationSql + " AND r.subject_id = @subject_id";
        if (operationNames is not null)
        {
            if (operationNames.Count == 0)
            {
                return Array.Empty<ItemGrant>();
            }

            sql += " AND o.name = ANY(@operation_names)";
        }

        var direct = new Dictionary<Guid, HashSet<string>>();
        await using (var command = new NpgsqlCommand(sql, connection))
        {
            command.Parameters.AddWithValue("now", now);
            command.Parameters.AddWithValue("subject_id", subjectId);
            if (operationNames is not null)
            {
                command.Parameters.AddWithValue("operation_names", operationNames.ToArray());
            }

            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                var itemId = reader.GetGuid(1);
                var operation = reader.GetString(4);
                if (!direct.TryGetValue(itemId, out var operations))
                {
                    operations = new HashSet<string>(StringComparer.Ordinal);
                    direct[itemId] = operations;
                }

                operations.Add(operation);
            }
        }

        var derived = scope == PermissionScope.Direct
            ? direct
            : await DeriveItemsAsync(connection, direct, scope, now, cancellationToken);

        if (itemTypeId is not null)
        {
            derived = await FilterItemsByTypeAsync(connection, derived, itemTypeId.Value, cancellationToken);
        }

        return derived
            .OrderBy(pair => pair.Key)
            .Select(pair => new ItemGrant(
                pair.Key,
                pair.Value.OrderBy(name => name, StringComparer.Ordinal).ToList()))
            .ToList();
    }

    /// <summary>
    /// Expand <c>role_item -&gt; operations</c> to the items the scope covers.
    /// </summary>
    /// <remarks>
    /// <para>
    /// <c>ANCESTORS</c>: a role on an item also grants on its descendants.
    /// <c>CONTAINERS</c>: additionally, a role on a container grants on the items
    /// linked into it.
    /// </para>
    /// <para>
    /// The operations of the containers are frozen into a snapshot before the
    /// walk. Reading them from the result while writing into it would let a
    /// permission obtained through one link travel through the next link, and
    /// the outcome would depend on the order of the rows. With a snapshot the
    /// walk crosses at most one link per path, whatever the order.
    /// </para>
    /// </remarks>
    private static async Task<Dictionary<Guid, HashSet<string>>> DeriveItemsAsync(
        NpgsqlConnection connection,
        Dictionary<Guid, HashSet<string>> direct,
        PermissionScope scope,
        DateTime now,
        CancellationToken cancellationToken)
    {
        if (direct.Count == 0)
        {
            return new Dictionary<Guid, HashSet<string>>();
        }

        var result = direct.ToDictionary(
            pair => pair.Key,
            pair => new HashSet<string>(pair.Value, StringComparer.Ordinal));

        // 1) descendants of every item the subject has a role on, in one query.
        var roleItems = new Dictionary<Guid, string?>();
        await using (var command = new NpgsqlCommand(
            "SELECT id, path FROM items WHERE id = ANY(@ids)", connection))
        {
            command.Parameters.AddWithValue("ids", direct.Keys.ToArray());
            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                roleItems[reader.GetGuid(0)] = reader.IsDBNull(1) ? null : reader.GetString(1);
            }
        }

        // A prefix is used only when the stored path is trustworthy. A broken
        // path would otherwise match unrelated rows and grant access.
        var prefixes = new List<(string Prefix, HashSet<string> Operations)>();
        foreach (var (itemId, operations) in direct)
        {
            var stored = roleItems.GetValueOrDefault(itemId);
            if (ItemService.ParsePath(stored, itemId) is null)
            {
                continue;
            }

            prefixes.Add((stored + "/", operations));
        }

        if (prefixes.Count > 0)
        {
            await using var command = new NpgsqlCommand(
                """
                SELECT id, path FROM items
                 WHERE path LIKE ANY(@patterns)
                """,
                connection);
            command.Parameters.AddWithValue(
                "patterns", prefixes.Select(prefix => prefix.Prefix + "%").ToArray());

            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                var descendantId = reader.GetGuid(0);
                var descendantPath = reader.IsDBNull(1) ? null : reader.GetString(1);
                if (descendantPath is null)
                {
                    continue;
                }

                foreach (var (prefix, operations) in prefixes)
                {
                    if (descendantPath.StartsWith(prefix, StringComparison.Ordinal))
                    {
                        if (!result.TryGetValue(descendantId, out var target))
                        {
                            target = new HashSet<string>(StringComparer.Ordinal);
                            result[descendantId] = target;
                        }

                        target.UnionWith(operations);
                    }
                }
            }
        }

        if (scope == PermissionScope.Ancestors)
        {
            return result;
        }

        // 2) members of every container in the derived set, through valid links.
        var snapshot = result.ToDictionary(
            pair => pair.Key,
            pair => pair.Value.ToArray());

        await using (var command = new NpgsqlCommand(
            """
            SELECT item_id, container_id FROM links
             WHERE container_id = ANY(@ids)
               AND (startdate IS NULL OR startdate <= @now)
               AND (enddate   IS NULL OR enddate   >= @now)
            """,
            connection))
        {
            command.Parameters.AddWithValue("ids", snapshot.Keys.ToArray());
            command.Parameters.AddWithValue("now", now);

            await using var reader = await command.ExecuteReaderAsync(cancellationToken);
            while (await reader.ReadAsync(cancellationToken))
            {
                if (reader.IsDBNull(0))
                {
                    continue;
                }

                var memberId = reader.GetGuid(0);
                var containerId = reader.GetGuid(1);
                if (!snapshot.TryGetValue(containerId, out var operations))
                {
                    continue;
                }

                if (!result.TryGetValue(memberId, out var target))
                {
                    target = new HashSet<string>(StringComparer.Ordinal);
                    result[memberId] = target;
                }

                target.UnionWith(operations);
            }
        }

        return result;
    }

    private static async Task<Dictionary<Guid, HashSet<string>>> FilterItemsByTypeAsync(
        NpgsqlConnection connection,
        Dictionary<Guid, HashSet<string>> grouped,
        Guid itemTypeId,
        CancellationToken cancellationToken)
    {
        if (grouped.Count == 0)
        {
            return new Dictionary<Guid, HashSet<string>>();
        }

        var allowed = new HashSet<Guid>();
        await using var command = new NpgsqlCommand(
            "SELECT id FROM items WHERE id = ANY(@ids) AND type_id = @type_id", connection);
        command.Parameters.AddWithValue("ids", grouped.Keys.ToArray());
        command.Parameters.AddWithValue("type_id", itemTypeId);
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        while (await reader.ReadAsync(cancellationToken))
        {
            allowed.Add(reader.GetGuid(0));
        }

        return grouped
            .Where(pair => allowed.Contains(pair.Key))
            .ToDictionary(pair => pair.Key, pair => pair.Value);
    }

    // ------------------------------------------------------------- lookups

    /// <summary>
    /// Identifiers of items on which <paramref name="subjectId"/> may do
    /// <paramref name="operationName"/>.
    /// </summary>
    public async Task<IReadOnlySet<Guid>> LookupItemsAsync(
        Guid subjectId,
        string operationName,
        Guid? itemTypeId = null,
        PermissionScope scope = PermissionScope.Direct,
        CancellationToken cancellationToken = default)
    {
        var grants = await ItemsOfSubjectAsync(
            subjectId, itemTypeId, scope, new[] { operationName }, cancellationToken);

        return grants.Select(grant => grant.ItemId).ToHashSet();
    }

    /// <summary>
    /// Identifiers of subjects that may do <paramref name="operationName"/> on
    /// <paramref name="itemId"/>.
    /// </summary>
    public async Task<IReadOnlySet<Guid>> LookupSubjectsAsync(
        Guid itemId,
        string operationName,
        Guid? subjectTypeId = null,
        PermissionScope scope = PermissionScope.Direct,
        CancellationToken cancellationToken = default)
    {
        var grants = await SubjectsOnItemAsync(
            itemId, subjectTypeId, scope, new[] { operationName }, cancellationToken);

        return grants.Select(grant => grant.SubjectId).ToHashSet();
    }

    // ---------------------------------------------------------- pagination

    public static Page<T> Paginate<T>(IReadOnlyList<T> values, int limit, int offset)
    {
        var page = values.Skip(offset).Take(limit).ToList();
        return new Page<T>(values.Count, limit, offset, page);
    }

    public async Task<Page<ItemGrant>> ItemsOfSubjectPageAsync(
        Guid subjectId,
        Guid? itemTypeId,
        PermissionScope scope,
        IReadOnlyCollection<string>? operationNames,
        int limit,
        int offset,
        CancellationToken cancellationToken = default)
    {
        var grants = await ItemsOfSubjectAsync(
            subjectId, itemTypeId, scope, operationNames, cancellationToken);
        return Paginate(grants, limit, offset);
    }

    public async Task<Page<SubjectGrant>> SubjectsOnItemPageAsync(
        Guid itemId,
        Guid? subjectTypeId,
        PermissionScope scope,
        IReadOnlyCollection<string>? operationNames,
        int limit,
        int offset,
        CancellationToken cancellationToken = default)
    {
        var grants = await SubjectsOnItemAsync(
            itemId, subjectTypeId, scope, operationNames, cancellationToken);
        return Paginate(grants, limit, offset);
    }

    // ---------------------------------------------------------- authorization

    /// <summary>
    /// Decide <paramref name="operationName"/> for many items in one round trip.
    /// </summary>
    /// <remarks>
    /// <paramref name="subjectId"/> is <b>required</b>: an authorization
    /// decision is always about one subject. Without it the query would silently
    /// match roles of other subjects and grant access, so a missing subject is a
    /// validation error, not "no filter".
    /// </remarks>
    public async Task<AuthorizationResult> AuthorizeManyAsync(
        IReadOnlyCollection<Guid> itemIds,
        string operationName,
        PermissionScope scope = PermissionScope.Direct,
        Guid? subjectId = null,
        bool explain = false,
        CancellationToken cancellationToken = default)
    {
        if (subjectId is null)
        {
            throw new ServiceException(
                "subject_id is required for an authorization decision",
                "subject_required",
                "RBACService.AuthorizeMany");
        }

        var requested = itemIds.Where(id => id != Guid.Empty).Distinct().ToList();
        if (requested.Count == 0 || string.IsNullOrEmpty(operationName))
        {
            return new AuthorizationResult(
                operationName, scope, Array.Empty<Guid>(), requested, Array.Empty<OperationGrant>());
        }

        var now = Now();
        await using var connection = await _database.OpenAsync(cancellationToken);

        var covered = await AuthorizationItemIdsManyAsync(
            connection, requested, scope, now, cancellationToken);

        var allIds = new List<Guid>();
        foreach (var ids in covered.Values)
        {
            foreach (var id in ids)
            {
                if (!allIds.Contains(id))
                {
                    allIds.Add(id);
                }
            }
        }

        var rows = await EffectiveRowsAsync(
            connection,
            allIds,
            now,
            new[] { subjectId.Value },
            new[] { operationName },
            cancellationToken);

        var grantingIds = rows.Select(row => row.ItemId).ToHashSet();
        var allowed = requested.Where(id => covered[id].Any(grantingIds.Contains)).ToList();
        var denied = requested.Where(id => !allowed.Contains(id)).ToList();

        var grants = new List<OperationGrant>();
        if (explain && allowed.Count > 0)
        {
            grants = rows
                .GroupBy(row => row.Operation)
                .OrderBy(group => group.Key, StringComparer.Ordinal)
                .Select(group => new OperationGrant(
                    group.Key,
                    group.Select(row => row.RoleId).Distinct().OrderBy(id => id).ToList(),
                    group.Select(row => row.RoleTypeId).Distinct().OrderBy(id => id).ToList(),
                    group.Select(row => row.SubjectId).Distinct().OrderBy(id => id).ToList(),
                    group.Select(row => row.ItemId).Distinct().OrderBy(id => id).ToList()))
                .ToList();
        }

        return new AuthorizationResult(operationName, scope, allowed, denied, grants);
    }

    /// <summary>Decide <paramref name="operationName"/> for a single item and one subject.</summary>
    public Task<AuthorizationResult> AuthorizeAsync(
        Guid itemId,
        string operationName,
        PermissionScope scope = PermissionScope.Direct,
        Guid? subjectId = null,
        bool explain = false,
        CancellationToken cancellationToken = default)
    {
        return AuthorizeManyAsync(
            new[] { itemId }, operationName, scope, subjectId, explain, cancellationToken);
    }

    /// <summary>
    /// Decide many <c>(subject, operation)</c> pairs on one item.
    /// </summary>
    /// <remarks>
    /// This is the shape an application needs when it renders one record and
    /// asks several questions about it. All pairs are answered with one query,
    /// so the cost does not grow with the number of pairs.
    /// </remarks>
    public async Task<PairsAuthorizationResult> AuthorizePairsAsync(
        Guid itemId,
        IReadOnlyCollection<PermissionQuery> queries,
        PermissionScope scope = PermissionScope.Direct,
        bool explain = false,
        CancellationToken cancellationToken = default)
    {
        var valid = queries.Where(query => query.SubjectId != Guid.Empty).ToList();
        if (valid.Count == 0)
        {
            return new PairsAuthorizationResult(itemId, scope, Array.Empty<PermissionDecision>());
        }

        var now = Now();
        await using var connection = await _database.OpenAsync(cancellationToken);

        var itemIds = await AuthorizationItemIdsAsync(itemId, scope, now, cancellationToken);
        var subjectIds = valid.Select(query => query.SubjectId).Distinct().ToList();
        var operationNames = valid.Select(query => query.Operation).Distinct().ToList();

        var rows = await EffectiveRowsAsync(
            connection, itemIds, now, subjectIds, operationNames, cancellationToken);

        var decisions = new List<PermissionDecision>(valid.Count);
        foreach (var query in valid)
        {
            var matching = rows
                .Where(row => row.SubjectId == query.SubjectId && row.Operation == query.Operation)
                .ToList();

            var grants = new List<OperationGrant>();
            if (explain && matching.Count > 0)
            {
                grants.Add(new OperationGrant(
                    query.Operation,
                    matching.Select(row => row.RoleId).Distinct().OrderBy(id => id).ToList(),
                    matching.Select(row => row.RoleTypeId).Distinct().OrderBy(id => id).ToList(),
                    matching.Select(row => row.SubjectId).Distinct().OrderBy(id => id).ToList(),
                    matching.Select(row => row.ItemId).Distinct().OrderBy(id => id).ToList()));
            }

            decisions.Add(new PermissionDecision(
                query.SubjectId, query.Operation, matching.Count > 0, grants));
        }

        return new PairsAuthorizationResult(itemId, scope, decisions);
    }

    // -------------------------------------------------------------- explain

    /// <summary>
    /// Every path that grants an operation to a subject on an item.
    /// </summary>
    /// <remarks>
    /// The candidate set is the same one <see cref="AuthorizeAsync"/> uses, so
    /// the result is non-empty exactly when the decision is positive. One record
    /// per source role and path, so a permission derived from several roles or
    /// containers is visible in full.
    /// </remarks>
    public async Task<IReadOnlyList<EffectivePermission>> ExplainAsync(
        Guid subjectId,
        Guid itemId,
        string operationName,
        PermissionScope scope = PermissionScope.Direct,
        CancellationToken cancellationToken = default)
    {
        var now = Now();
        await using var connection = await _database.OpenAsync(cancellationToken);

        var itemIds = await AuthorizationItemIdsAsync(itemId, scope, now, cancellationToken);
        var rows = await EffectiveRowsAsync(
            connection, itemIds, now, new[] { subjectId }, new[] { operationName }, cancellationToken);

        if (rows.Count == 0)
        {
            return Array.Empty<EffectivePermission>();
        }

        // Which containers are directly linked to the evaluated item, so a role
        // on a container can be classified as CONTAINER rather than ANCESTOR.
        var containers = new HashSet<Guid>();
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

        var ancestors = new HashSet<Guid>(await _items.AncestorIdsAsync(itemId, cancellationToken));

        var result = new List<EffectivePermission>();
        var seen = new HashSet<(Guid RoleId, Guid GrantedOn, PermissionPath Path)>();

        foreach (var row in rows)
        {
            var path = ClassifyPath(row.ItemId, itemId, ancestors, containers);
            if (!seen.Add((row.RoleId, row.ItemId, path)))
            {
                continue;
            }

            result.Add(new EffectivePermission(
                row.SubjectId,
                itemId,
                row.Operation,
                row.RoleId,
                row.RoleTypeId,
                row.ItemId,
                path));
        }

        return result;
    }

    private static PermissionPath ClassifyPath(
        Guid grantedOn,
        Guid evaluated,
        IReadOnlySet<Guid> ancestors,
        IReadOnlySet<Guid> containers)
    {
        if (grantedOn == evaluated)
        {
            return PermissionPath.Direct;
        }

        if (containers.Contains(grantedOn))
        {
            return PermissionPath.Container;
        }

        if (ancestors.Contains(grantedOn))
        {
            return PermissionPath.Ancestor;
        }

        // A role on an ancestor of a container: the item is not an ancestor of
        // the evaluated item, but it is reachable through a container.
        return PermissionPath.ContainerAncestor;
    }
}


