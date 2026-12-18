import grpc
import pytest

from xai_sdk import AsyncClient
from xai_sdk.chat import user

from .. import server


@pytest.fixture(scope="session")
def test_server_port():
    with server.run_test_server() as port:
        yield port


@pytest.fixture
def test_management_server_port():
    with server.run_test_management_server() as port:
        yield port


@pytest.mark.asyncio(loop_scope="session")
async def test_client(test_server_port):
    client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{test_server_port}")

    api_key = await client.auth.get_api_key_info()
    assert api_key.redacted_api_key == "1**"


@pytest.mark.asyncio(loop_scope="session")
async def test_client_wrong_api_key(test_server_port):
    client = AsyncClient(api_key=server.API_KEY + "bad", api_host=f"localhost:{test_server_port}")

    with pytest.raises(grpc.RpcError):
        await client.auth.get_api_key_info()


@pytest.mark.asyncio(loop_scope="session")
async def test_unified_client(test_server_port, test_management_server_port):
    client = AsyncClient(
        api_key=server.API_KEY,
        api_host=f"localhost:{test_server_port}",
        management_api_key=server.MANAGEMENT_API_KEY,
        management_api_host=f"localhost:{test_management_server_port}",
    )
    assert await client.collections.list() is not None
    assert (
        await client.collections.search(
            query="test-query-1",
            collection_ids=["test-collection-1"],
            instructions="Short test search.",
            retrieval_mode="keyword",
        )
        is not None
    )


@pytest.mark.asyncio(loop_scope="session")
async def test_unified_client_always_requires_api_key(test_server_port, test_management_server_port, monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(ValueError) as e:
        AsyncClient(
            api_host=f"localhost:{test_server_port}",
            management_api_key=server.MANAGEMENT_API_KEY,
            management_api_host=f"localhost:{test_management_server_port}",
        )

    assert (
        e.value.args[0]
        == "Trying to read the xAI API key from the XAI_API_KEY environment variable but it doesn't exist."
    )


@pytest.mark.asyncio(loop_scope="session")
async def test_client_requires_management_api_key_for_management_endpoints(test_management_server_port, monkeypatch):
    monkeypatch.delenv("XAI_MANAGEMENT_KEY", raising=False)
    client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{test_management_server_port}")
    with pytest.raises(ValueError) as e:
        await client.collections.list()

    assert e.value.args[0] == "Please provide a management API key."


@pytest.mark.asyncio(loop_scope="session")
async def test_retries():
    with server.run_test_server(initial_failures=1) as port:
        client = AsyncClient(
            api_key=server.API_KEY,
            api_host=f"localhost:{port}",
            channel_options=[
                ("grpc.enable_retries", 0),
            ],
        )

        with pytest.raises(grpc.RpcError):
            await client.auth.get_api_key_info()

    with server.run_test_server(initial_failures=1) as port:
        client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{port}")

        api_key = await client.auth.get_api_key_info()
        assert api_key.redacted_api_key == "1**"


@pytest.mark.asyncio(loop_scope="session")
async def test_timeout_unary_unary():
    with server.run_test_server(response_delay_seconds=2) as port:
        client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{port}", timeout=1)

        with pytest.raises(grpc.aio.AioRpcError) as exc:
            chat = client.chat.create(model="grok-3")
            chat.append(user("Hello, world!"))
            await chat.sample()

        assert exc.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED  # type: ignore


@pytest.mark.asyncio(loop_scope="session")
async def test_timeout_unary_stream():
    with server.run_test_server(response_delay_seconds=2) as port:
        client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{port}", timeout=1)

        with pytest.raises(grpc.aio.AioRpcError) as exc:
            chat = client.chat.create(model="grok-3")
            chat.append(user("Hello, world!"))
            async for _, _ in chat.stream():
                pass

        assert exc.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED  # type: ignore


@pytest.mark.asyncio(loop_scope="session")
async def test_insecure_client_auth():
    """Test that insecure client works with auth interceptors."""
    with server.run_test_server() as port:
        client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{port}", use_insecure_channel=True)

        api_key = await client.auth.get_api_key_info()
        assert api_key.redacted_api_key == "1**"


@pytest.mark.asyncio(loop_scope="session")
async def test_insecure_client_wrong_api_key():
    """Test that insecure client fails with wrong API key."""
    with server.run_test_server() as port:
        client = AsyncClient(api_key=server.API_KEY + "bad", api_host=f"localhost:{port}", use_insecure_channel=True)

        with pytest.raises(grpc.aio.AioRpcError):
            await client.auth.get_api_key_info()


@pytest.mark.asyncio(loop_scope="session")
async def test_insecure_client_timeout_unary_unary():
    """Test that insecure client timeout works for unary-unary calls."""
    with server.run_test_server(response_delay_seconds=2) as port:
        client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{port}", timeout=1, use_insecure_channel=True)

        with pytest.raises(grpc.aio.AioRpcError) as exc:
            chat = client.chat.create(model="grok-3")
            chat.append(user("Hello, world!"))
            await chat.sample()

        assert exc.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED  # type: ignore


@pytest.mark.asyncio(loop_scope="session")
async def test_insecure_client_timeout_unary_stream():
    """Test that insecure client timeout works for unary-stream calls."""
    with server.run_test_server(response_delay_seconds=2) as port:
        client = AsyncClient(api_key=server.API_KEY, api_host=f"localhost:{port}", timeout=1, use_insecure_channel=True)

        with pytest.raises(grpc.aio.AioRpcError) as exc:
            chat = client.chat.create(model="grok-3")
            chat.append(user("Hello, world!"))
            async for _, _ in chat.stream():
                pass

        assert exc.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED  # type: ignore


@pytest.mark.asyncio(loop_scope="session")
async def test_insecure_client_with_metadata():
    """Test that insecure client works with additional metadata."""
    with server.run_test_server() as port:
        client = AsyncClient(
            api_key=server.API_KEY,
            api_host=f"localhost:{port}",
            metadata=(("custom-header", "custom-value"), ("another-header", "another-value")),
            use_insecure_channel=True,
        )

        # This should work - the metadata is sent but we don't validate it server-side
        api_key = await client.auth.get_api_key_info()
        assert api_key.redacted_api_key == "1**"


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize(
    "host", ["https://api.x.ai", "http://localhost:50051", "https://us.api.grok.com/v1", "HTTPS://api.x.ai"]
)
@pytest.mark.parametrize("host_arg", ["api_host", "management_api_host"])
async def test_client_rejects_url_as_host(host, host_arg):
    with pytest.raises(ValueError) as e:
        AsyncClient(api_key=server.API_KEY, management_api_key=server.MANAGEMENT_API_KEY, **{host_arg: host})

    assert f"`{host_arg}` must be a host name" in e.value.args[0]
    assert repr(host) in e.value.args[0]


@pytest.mark.asyncio(loop_scope="session")
async def test_client_accepts_bare_hosts():
    await AsyncClient(api_key=server.API_KEY, api_host="us.api.grok.com").close()
    await AsyncClient(api_key=server.API_KEY, api_host="api.x.ai:443").close()
    await AsyncClient(api_key=server.API_KEY, api_host="dns:///api.x.ai:443").close()
