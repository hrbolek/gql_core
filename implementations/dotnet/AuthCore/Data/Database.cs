using Npgsql;

namespace AuthCore.Data;

/// <summary>
/// Connection factory for the shared PostgreSQL schema.
/// </summary>
/// <remarks>
/// The schema is created by the <c>migrate</c> service from
/// <c>contract/schema.sql</c>, so this class never creates or drops tables. It
/// only opens connections.
/// </remarks>
public sealed class Database
{
    private readonly string _connectionString;

    public Database(string connectionString)
    {
        _connectionString = connectionString;
    }

    /// <summary>
    /// Build the connection string from the same environment variables the
    /// Python implementation reads, so one deployment configuration works for
    /// every implementation.
    /// </summary>
    public static Database FromEnvironment()
    {
        var explicitString = Environment.GetEnvironmentVariable("CONNECTION_STRING");
        if (!string.IsNullOrWhiteSpace(explicitString))
        {
            return new Database(explicitString);
        }

        var builder = new NpgsqlConnectionStringBuilder
        {
            Host = HostWithoutPort(Environment.GetEnvironmentVariable("POSTGRES_HOST") ?? "localhost:5432"),
            Port = PortFrom(Environment.GetEnvironmentVariable("POSTGRES_HOST") ?? "localhost:5432"),
            Username = Environment.GetEnvironmentVariable("POSTGRES_USER") ?? "postgres",
            Password = Environment.GetEnvironmentVariable("POSTGRES_PASSWORD") ?? "example",
            Database = Environment.GetEnvironmentVariable("POSTGRES_DB") ?? "data",
            // A pilot runs a handful of requests at a time; a small pool keeps
            // the database from being exhausted by one process.
            MaxPoolSize = 20,
            Timeout = 15,
            CommandTimeout = 30,
        };
        return new Database(builder.ConnectionString);
    }

    private static string HostWithoutPort(string hostWithPort)
    {
        var separator = hostWithPort.LastIndexOf(':');
        return separator > 0 ? hostWithPort[..separator] : hostWithPort;
    }

    private static int PortFrom(string hostWithPort)
    {
        var separator = hostWithPort.LastIndexOf(':');
        return separator > 0 && int.TryParse(hostWithPort[(separator + 1)..], out var port)
            ? port
            : 5432;
    }

    public async Task<NpgsqlConnection> OpenAsync(CancellationToken cancellationToken = default)
    {
        var connection = new NpgsqlConnection(_connectionString);
        await connection.OpenAsync(cancellationToken);
        return connection;
    }

    /// <summary>Whether the database answers a trivial query.</summary>
    public async Task<bool> IsHealthyAsync(CancellationToken cancellationToken = default)
    {
        try
        {
            await using var connection = await OpenAsync(cancellationToken);
            await using var command = new NpgsqlCommand("SELECT 1", connection);
            await command.ExecuteScalarAsync(cancellationToken);
            return true;
        }
        catch
        {
            return false;
        }
    }
}
