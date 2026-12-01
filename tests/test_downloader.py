import httpx
import pytest

from pipeline.bronze.downloader import download_file


def _client(statuses):
    calls = []

    def handler(request):
        calls.append(request.url)
        status = statuses[min(len(calls), len(statuses)) - 1]
        return httpx.Response(status, content=b"data" if status == 200 else b"")

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_download_retries_server_errors(tmp_path):
    client, calls = _client([500, 502, 200])
    dest = tmp_path / "x.parquet"
    download_file("https://example.test/x.parquet", dest, client, backoff=0)
    assert dest.read_bytes() == b"data"
    assert len(calls) == 3


def test_download_gives_up_after_retries(tmp_path):
    client, calls = _client([500])
    with pytest.raises(httpx.HTTPStatusError):
        download_file("https://example.test/x.parquet", tmp_path / "x.parquet", client, retries=3, backoff=0)
    assert len(calls) == 3


def test_download_does_not_retry_client_errors(tmp_path):
    client, calls = _client([404])
    with pytest.raises(httpx.HTTPStatusError):
        download_file("https://example.test/x.parquet", tmp_path / "x.parquet", client, backoff=0)
    assert len(calls) == 1
