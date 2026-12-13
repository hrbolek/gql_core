using System.Text.Json;

namespace AuthCore.Api;

/// <summary>
/// JSON naming policy that produces the snake_case names of the contract.
/// </summary>
/// <remarks>
/// The contract is snake_case (<c>item_id</c>, <c>roletype_id</c>,
/// <c>startdate</c>), because it is generated from the Python implementation and
/// is what every client already speaks. A camelCase policy would rename every
/// field and break every client, so the policy is explicit here rather than
/// relying on a default.
/// </remarks>
public sealed class SnakeCaseNamingPolicy : JsonNamingPolicy
{
    public static readonly SnakeCaseNamingPolicy Instance = new();

    public override string ConvertName(string name)
    {
        if (string.IsNullOrEmpty(name))
        {
            return name;
        }

        var builder = new System.Text.StringBuilder(name.Length + 4);
        for (var index = 0; index < name.Length; index++)
        {
            var current = name[index];
            if (char.IsUpper(current))
            {
                if (index > 0)
                {
                    builder.Append('_');
                }

                builder.Append(char.ToLowerInvariant(current));
            }
            else
            {
                builder.Append(current);
            }
        }

        return builder.ToString();
    }
}
