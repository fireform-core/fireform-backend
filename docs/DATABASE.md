# Database and API Management

This guide explains how the FireForm database is initialized and how to check
that the API can reach it. For the full local setup, start with the
[Setup Guide](1.%20SETUP.md).

## Database Setup

The supported local setup runs the backend with Docker:

```bash
make init
make fireform
```

`make init` creates `docker/.env.dev` from the example file. `make fireform`
builds and starts the containers; the app entrypoint runs database migrations
on startup, so there is no separate database initialization command to run.

The Docker setup uses PostgreSQL. SQLite is used in desktop/local contexts,
so do not expect a `.db` file in the project root after starting the Docker
setup.

## Running the API

Once `make fireform` finishes, the API is available at
<http://localhost:8000>. Useful day-to-day commands:

```bash
make up    # start containers again
make down  # stop containers, data is preserved
make logs  # stream container logs
```

## Testing Endpoints

1. Check the health endpoint: <http://localhost:8000/api/v1/health>.
2. Open the Swagger UI at <http://localhost:8000/docs>.
3. Expand an endpoint, click **Try it out**, fill in the data, and click
   **Execute**.

If the containers start but the API does not respond, check `make logs-app`.
Migrations run on startup, so the API can take a few seconds to answer.

## Database Visualization

The PostgreSQL data lives in a Docker volume and is preserved across
`make down`. To inspect it, connect with your usual PostgreSQL client using
the settings in `docker/.env.dev`, or open a shell in the app container with
`make shell`.

Only use `make super-clean` when you intend to delete all local data,
including the database volume.
