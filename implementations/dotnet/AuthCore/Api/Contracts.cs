using System.Text.Json.Serialization;

namespace AuthCore.Api;

// Wire models of the HTTP API. They mirror contract/openapi.json exactly: the
// property names, the nullability and the shape of every response are part of
// the contract, so a client written against the Python implementation works
// against this one without a change.
//
// The contract is snake_case (`item_id`, `roletype_id`, `startdate`). The
// serializer policy is set to snake_case in Program.cs, so most C# property
// names never reach the wire. A few contract names are irregular and would be
// renamed by the policy, so they carry an explicit [JsonPropertyName]:
//
//   roletype_id / roletype_ids   not role_type_id
//   startdate / enddate          not start_date
//   lastchange                   not last_change
//
// Getting one of these wrong silently sends a default value, which is how a
// role ends up with an all-zero role type.

public sealed record ItemTypeCreateRequest(Guid? Id, string Name, Guid? ParentId);

public sealed record ItemTypeReadResponse(
    Guid Id, string Name, Guid? ParentId, Guid? TypeId);

public sealed record ItemCreateRequest(Guid? Id, Guid? TypeId, Guid? ParentId);

public sealed record ItemReadResponse(
    Guid Id,
    Guid? TypeId,
    Guid? ParentId,
    DateTime? Created,
    [property: JsonPropertyName("lastchange")] DateTime? LastChange);

public sealed record LinkCreateRequest(
    Guid ItemId,
    Guid ContainerId,
    [property: JsonPropertyName("startdate")] DateTime? StartDate,
    [property: JsonPropertyName("enddate")] DateTime? EndDate);

public sealed record LinkReadResponse(
    Guid Id,
    Guid? ItemId,
    Guid? ContainerId,
    [property: JsonPropertyName("startdate")] DateTime? StartDate,
    [property: JsonPropertyName("enddate")] DateTime? EndDate,
    bool Valid);

public sealed record RoleCreateRequest(
    Guid ItemId,
    [property: JsonPropertyName("roletype_id")] Guid RoleTypeId,
    Guid SubjectId,
    bool? Deputy,
    [property: JsonPropertyName("startdate")] DateTime? StartDate,
    [property: JsonPropertyName("enddate")] DateTime? EndDate);

public sealed record RoleReadResponse(
    Guid Id,
    Guid? ItemId,
    Guid? SubjectId,
    [property: JsonPropertyName("roletype_id")] Guid? RoleTypeId,
    bool? Deputy,
    [property: JsonPropertyName("startdate")] DateTime? StartDate,
    [property: JsonPropertyName("enddate")] DateTime? EndDate,
    bool Valid);

public sealed record RoleTypeCreateRequest(Guid? Id, string Name, Guid? ParentId);

public sealed record RoleTypeReadResponse(Guid Id, string Name, Guid? ParentId);

public sealed record OperationCreateRequest(string Name, string? Description);

public sealed record OperationReadResponse(string Name, string? Description);

public sealed record OperationAssignRequest(string OperationName);

public sealed record GrantReadResponse(
    string Operation,
    IReadOnlyList<Guid> RoleIds,
    [property: JsonPropertyName("roletype_ids")] IReadOnlyList<Guid> RoleTypeIds,
    IReadOnlyList<Guid> SubjectIds,
    IReadOnlyList<Guid> ItemIds);

public sealed record PermissionsReadResponse(
    Guid ItemId, IReadOnlyList<string> Operations, IReadOnlyList<GrantReadResponse> Grants);

public sealed record HealthReadResponse(string Status, bool Database);

public sealed record AuthorizeRequest(
    string Operation,
    IReadOnlyList<Guid> ItemIds,
    Guid SubjectId,
    string Scope = "direct",
    bool Explain = false);

public sealed record AuthorizeResponse(
    string Operation,
    string Scope,
    IReadOnlyList<Guid> Allowed,
    IReadOnlyList<Guid> Denied,
    IReadOnlyList<GrantReadResponse> Grants);

public sealed record PermissionQueryRead(Guid SubjectId, string Operation);

public sealed record PermissionDecisionRead(
    Guid SubjectId, string Operation, bool Allowed, IReadOnlyList<GrantReadResponse> Grants);

public sealed record PairsAuthorizeRequest(
    IReadOnlyList<PermissionQueryRead> Queries, string Scope = "direct", bool Explain = false);

public sealed record PairsAuthorizeResponse(
    Guid ItemId, string Scope, IReadOnlyList<PermissionDecisionRead> Decisions);

public sealed record SubjectGrantRead(Guid SubjectId, IReadOnlyList<string> Operations);

public sealed record ItemGrantRead(Guid ItemId, IReadOnlyList<string> Operations);

public sealed record SubjectsOnItemRead(
    Guid ItemId, string Scope, IReadOnlyList<SubjectGrantRead> Subjects);

public sealed record ItemsOfSubjectRead(
    Guid SubjectId, string Scope, IReadOnlyList<ItemGrantRead> Items);

public sealed record OperationsRead(
    Guid ItemId, Guid SubjectId, string Scope, IReadOnlyList<string> Operations);

public sealed record LookupItemsRead(
    Guid SubjectId, string Operation, string Scope, IReadOnlyList<Guid> ItemIds);

public sealed record LookupSubjectsRead(
    Guid ItemId, string Operation, string Scope, IReadOnlyList<Guid> SubjectIds);

public sealed record PageMeta(int Total, int Limit, int Offset);

public sealed record ItemsOfSubjectPageRead(
    Guid SubjectId, string Scope, PageMeta Page, IReadOnlyList<ItemGrantRead> Items);

public sealed record SubjectsOnItemPageRead(
    Guid ItemId, string Scope, PageMeta Page, IReadOnlyList<SubjectGrantRead> Subjects);

public sealed record EffectivePermissionRead(
    Guid SubjectId,
    Guid ItemId,
    string OperationName,
    Guid? RoleId,
    [property: JsonPropertyName("roletype_id")] Guid? RoleTypeId,
    Guid? GrantedOnItemId,
    string Path);

public sealed record ExplainRead(
    Guid SubjectId,
    Guid ItemId,
    string Operation,
    string Scope,
    IReadOnlyList<EffectivePermissionRead> Paths);

public sealed record MoveItemRequest(Guid? NewParentId);

public sealed record RoleValidityRequest(
    [property: JsonPropertyName("startdate")] DateTime? StartDate,
    [property: JsonPropertyName("enddate")] DateTime? EndDate);

public sealed record LinkValidityRequest(
    [property: JsonPropertyName("startdate")] DateTime? StartDate,
    [property: JsonPropertyName("enddate")] DateTime? EndDate);

/// <summary>Body of a service failure, matching the Python error handler.</summary>
public sealed record ErrorResponse(string Detail, string Code, string? Location);

/// <summary>
/// Upper bound of one authorization batch.
/// </summary>
/// <remarks>
/// A batch is answered with a bounded number of SQL queries, but the response
/// and the in-memory work still grow with the input. The limit keeps one caller
/// from turning a single request into an unbounded amount of work.
/// </remarks>
public static class Limits
{
    public const int MaxBatchSize = 1000;
}
