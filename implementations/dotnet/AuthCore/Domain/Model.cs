namespace AuthCore.Domain;

/// <summary>
/// How far a permission lookup reaches.
/// </summary>
/// <remarks>
/// The wire values are the same in every implementation: <c>direct</c>,
/// <c>ancestors</c>, <c>containers</c>.
/// </remarks>
public enum PermissionScope
{
    Direct,
    Ancestors,
    Containers,
}

public static class PermissionScopeExtensions
{
    public static string ToWire(this PermissionScope scope) => scope switch
    {
        PermissionScope.Direct => "direct",
        PermissionScope.Ancestors => "ancestors",
        PermissionScope.Containers => "containers",
        _ => throw new ArgumentOutOfRangeException(nameof(scope)),
    };

    /// <summary>Parse a wire value, rejecting anything unknown.</summary>
    public static bool TryParse(string? value, out PermissionScope scope)
    {
        switch (value)
        {
            case "direct":
                scope = PermissionScope.Direct;
                return true;
            case "ancestors":
                scope = PermissionScope.Ancestors;
                return true;
            case "containers":
                scope = PermissionScope.Containers;
                return true;
            default:
                scope = PermissionScope.Direct;
                return false;
        }
    }
}

/// <summary>
/// How an effective permission was derived.
/// </summary>
public enum PermissionPath
{
    Direct,
    Ancestor,
    Container,
    ContainerAncestor,
}

public static class PermissionPathExtensions
{
    public static string ToWire(this PermissionPath path) => path switch
    {
        PermissionPath.Direct => "direct",
        PermissionPath.Ancestor => "ancestor",
        PermissionPath.Container => "container",
        PermissionPath.ContainerAncestor => "container_ancestor",
        _ => throw new ArgumentOutOfRangeException(nameof(path)),
    };
}

/// <summary>
/// One operation granted on an item, with the roles that grant it.
/// </summary>
public sealed record OperationGrant(
    string Operation,
    IReadOnlyList<Guid> RoleIds,
    IReadOnlyList<Guid> RoleTypeIds,
    IReadOnlyList<Guid> SubjectIds,
    IReadOnlyList<Guid> ItemIds);

/// <summary>
/// One element of the logical permission set, with its provenance.
/// </summary>
public sealed record EffectivePermission(
    Guid SubjectId,
    Guid ItemId,
    string OperationName,
    Guid? RoleId = null,
    Guid? RoleTypeId = null,
    Guid? GrantedOnItemId = null,
    PermissionPath Path = PermissionPath.Direct,
    Guid? LinkId = null,
    Guid? ContainerId = null);

/// <summary>
/// Outcome of an authorization decision.
/// </summary>
public sealed record AuthorizationResult(
    string Operation,
    PermissionScope Scope,
    IReadOnlyList<Guid> Allowed,
    IReadOnlyList<Guid> Denied,
    IReadOnlyList<OperationGrant> Grants)
{
    public bool IsAllowed => Allowed.Count > 0 && Denied.Count == 0;
}

/// <summary>One subject/operation question about an item.</summary>
public sealed record PermissionQuery(Guid SubjectId, string Operation);

/// <summary>Answer to one subject/operation question.</summary>
public sealed record PermissionDecision(
    Guid SubjectId,
    string Operation,
    bool Allowed,
    IReadOnlyList<OperationGrant> Grants);

/// <summary>Outcome of deciding many subject/operation pairs on one item.</summary>
public sealed record PairsAuthorizationResult(
    Guid ItemId,
    PermissionScope Scope,
    IReadOnlyList<PermissionDecision> Decisions);

/// <summary>A subject that holds a role on an item, with the operations granted.</summary>
public sealed record SubjectGrant(Guid SubjectId, IReadOnlyList<string> Operations);

/// <summary>An item a subject holds a role on, with the operations granted.</summary>
public sealed record ItemGrant(Guid ItemId, IReadOnlyList<string> Operations);

/// <summary>One page of a result.</summary>
public sealed record Page<T>(int Total, int Limit, int Offset, IReadOnlyList<T> Items);

/// <summary>
/// A service level failure carrying a stable machine readable code.
/// </summary>
/// <remarks>
/// The codes are part of the contract: the HTTP layer maps them to status codes
/// and the conformance runner compares them. They must match the Python
/// implementation exactly.
/// </remarks>
public sealed class ServiceException : Exception
{
    public ServiceException(string message, string code, string? location = null)
        : base(message)
    {
        Code = code;
        Location = location;
    }

    public string Code { get; }

    public string? Location { get; }
}

/// <summary>The item tree is inconsistent, so the service refuses to start.</summary>
public sealed class TopologyException : Exception
{
    public TopologyException(IReadOnlyList<TopologyProblem> problems)
        : base($"{problems.Count} item(s) have an inconsistent materialized path")
    {
        Problems = problems;
    }

    public IReadOnlyList<TopologyProblem> Problems { get; }
}

public sealed record TopologyProblem(Guid ItemId, string? Stored, string? Expected, string Reason);
