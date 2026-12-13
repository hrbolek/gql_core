using System.Security.Cryptography;
using System.Text;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Filters;

namespace AuthCore.Filters;

/// <summary>
/// Guard of the administrative endpoints.
/// </summary>
/// <remarks>
/// <para>
/// The authorization queries and the operations that change authorization data
/// are separated by route prefix. Queries live under <c>/</c> and are meant to
/// be readable by any client that may see the organizational structure. Writes
/// live under <c>/admin</c> and are meant to be reachable only by trusted
/// clients.
/// </para>
/// <para>
/// The mechanism is deliberately simple: a shared secret in the
/// <c>X-Admin-Key</c> header. It is not an identity provider and does not
/// replace one. When <c>ADMIN_API_KEY</c> is not set, every admin request is
/// refused, so a misconfigured deployment fails closed instead of exposing
/// writes.
/// </para>
/// </remarks>
public sealed class AdminKeyFilter : IAuthorizationFilter
{
    public const string EnvironmentVariable = "ADMIN_API_KEY";
    public const string HeaderName = "X-Admin-Key";

    public static string? ConfiguredKey()
    {
        var value = Environment.GetEnvironmentVariable(EnvironmentVariable);
        return string.IsNullOrEmpty(value) ? null : value;
    }

    public void OnAuthorization(AuthorizationFilterContext context)
    {
        var expected = ConfiguredKey();
        if (expected is null)
        {
            context.Result = new NotFoundObjectResult(new { detail = "admin API is disabled" });
            return;
        }

        var provided = context.HttpContext.Request.Headers[HeaderName].ToString();
        if (string.IsNullOrEmpty(provided) || !ConstantTimeEquals(provided, expected))
        {
            context.Result = new UnauthorizedObjectResult(
                new { detail = "invalid or missing admin key" });
        }
    }

    /// <summary>
    /// Compare two secrets without leaking how many leading characters matched.
    /// </summary>
    /// <remarks>
    /// A plain <c>==</c> returns as soon as it finds a difference, so the time
    /// it takes depends on the input. An attacker who can measure response times
    /// could recover the key one character at a time.
    /// </remarks>
    private static bool ConstantTimeEquals(string left, string right)
    {
        var leftBytes = Encoding.UTF8.GetBytes(left);
        var rightBytes = Encoding.UTF8.GetBytes(right);
        return CryptographicOperations.FixedTimeEquals(leftBytes, rightBytes);
    }
}
