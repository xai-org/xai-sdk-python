import asyncio
import datetime
import os
from typing import Any, AsyncIterator, BinaryIO, Callable, Iterator, Literal, Optional, Protocol, Union

import grpc
from pydantic import TypeAdapter
from typing_extensions import NotRequired, TypedDict

from .proto import files_pb2, files_pb2_grpc, image_pb2

# Chunk size for file uploads (3 MiB)
_CHUNK_SIZE = 3 << 20

Order = Literal["asc", "desc"]
SortBy = Literal["created_at", "filename", "size"]


def _expires_after_to_seconds(expires_after: Optional[Union[datetime.timedelta, int]]) -> Optional[int]:
    """Convert an `expires_after` argument (timedelta or int seconds) to integer seconds, or None."""
    if expires_after is None:
        return None
    if isinstance(expires_after, datetime.timedelta):
        return int(expires_after.total_seconds())
    return expires_after


class PublicUrlOptions(TypedDict, total=False):
    """Options for creating a public URL alongside file storage.

    Attributes:
        expires_after: Seconds (or ``timedelta``) until the public URL expires.
            Independent of the file's ``expires_after`` -- the file remains
            accessible via authenticated endpoints after the public URL expires.
            If omitted, the public URL inherits the file's TTL, or remains
            valid indefinitely if the file has no TTL.
    """

    expires_after: Union[datetime.timedelta, int]


# Accept either True (create with defaults) or a PublicUrlOptions dict.
PublicUrlInput = Union[bool, PublicUrlOptions]


class StorageOptions(TypedDict):
    """Options for storing generated assets in the Files API.

    Attributes:
        filename: Filename for the stored file (required).
        expires_after: Time until the stored file auto-deletes. Accepts an
            ``int`` (seconds) or a ``datetime.timedelta``.
        public_url: ``True`` to create a public URL with default TTL behavior
            (inherits the file's TTL, or no expiry if the file has none).
            Pass ``{"expires_after": <seconds>}`` to set an independent TTL
            on the public URL. Omit entirely to store the file privately.
    """

    filename: str
    expires_after: NotRequired[Union[datetime.timedelta, int]]
    public_url: NotRequired[PublicUrlInput]


# Validates StorageOptions dicts at runtime (required keys, types, and the
# bool-or-PublicUrlOptions `public_url` union). Raises pydantic.ValidationError.
StorageOptionsValidator = TypeAdapter(StorageOptions)


def _resolve_storage_options_pb(
    storage_options: Union[StorageOptions, image_pb2.StorageOptions],
) -> image_pb2.StorageOptions:
    """Converts a StorageOptions TypedDict or proto into a StorageOptions protobuf message."""
    if isinstance(storage_options, image_pb2.StorageOptions):
        return storage_options

    validated = StorageOptionsValidator.validate_python(storage_options)
    pb = image_pb2.StorageOptions(
        filename=validated["filename"],
        expires_after=_expires_after_to_seconds(validated.get("expires_after")),
    )
    public_url = validated.get("public_url")
    if public_url is True:
        # True = create public URL with defaults (no independent expiry).
        pb.public_url.CopyFrom(image_pb2.PublicUrlOptions())
    elif isinstance(public_url, dict):
        pb.public_url.CopyFrom(
            image_pb2.PublicUrlOptions(
                expires_after=_expires_after_to_seconds(public_url.get("expires_after")),
            )
        )
    return pb


class ProgressBarLike(Protocol):
    """Protocol for tqdm-like progress bars."""

    def update(self, n: int) -> Any:
        """Update progress by n units."""
        ...


# Type for progress tracking - either a callable or an object with update() method
ProgressCallback = Union[Callable[[int, int], None], Callable[[int], None], ProgressBarLike, None]

# Type for batch upload completion callbacks
BatchUploadCallback = Callable[[int, Union[str, BinaryIO], Union["files_pb2.File", BaseException]], None]


def _upload_reraising_chunk_errors(
    upload_file: Callable[[Iterator[files_pb2.UploadFileChunk]], files_pb2.File],
    chunks: Iterator[files_pb2.UploadFileChunk],
) -> files_pb2.File:
    """Calls `upload_file(chunks)` and re-raises an exception raised while producing the chunks.

    gRPC consumes a client-streaming request iterator itself and hides its exceptions behind
    `RpcError(UNKNOWN, "Exception iterating requests!")`, so a read error would never reach the caller.
    """
    errors: list[Exception] = []

    def recorded() -> Iterator[files_pb2.UploadFileChunk]:
        try:
            yield from chunks
        except Exception as e:
            errors.append(e)
            raise

    try:
        return upload_file(recorded())
    except grpc.RpcError as e:
        # Only replace the UNKNOWN status gRPC reports for a failed request iterator; a status sent
        # by the server is passed through even if a chunk failed after it arrived.
        if errors and isinstance(e, grpc.Call) and e.code() == grpc.StatusCode.UNKNOWN:
            raise errors[0] from None
        raise


async def _async_upload_reraising_chunk_errors(
    upload_file: Callable[[AsyncIterator[files_pb2.UploadFileChunk]], Any],
    chunks: AsyncIterator[files_pb2.UploadFileChunk],
) -> files_pb2.File:
    """Async variant of `_upload_reraising_chunk_errors`.

    The aio stack cancels the call when the request iterator raises, which surfaces as
    `asyncio.CancelledError` instead of the original exception.
    """
    errors: list[Exception] = []

    async def recorded() -> AsyncIterator[files_pb2.UploadFileChunk]:
        try:
            async for chunk in chunks:
                yield chunk
        except Exception as e:
            errors.append(e)
            raise

    try:
        return await upload_file(recorded())
    except asyncio.CancelledError:
        if errors:
            raise errors[0] from None
        raise


class BaseClient:
    """Base Client for interacting with the `Files` API."""

    _stub: files_pb2_grpc.FilesStub

    def __init__(self, channel: Union[grpc.Channel, grpc.aio.Channel]):
        """Creates a new client based on a gRPC channel."""
        self._stub = files_pb2_grpc.FilesStub(channel)


def _invoke_progress(
    progress: ProgressCallback, chunk_size: int, cumulative_bytes: int, total_bytes: int | None = None
) -> None:
    """Invoke progress callback, supporting both callable and tqdm-like objects.

    Args:
        progress: Either a callable or an object with an update() method (like tqdm).
        chunk_size: Size of the chunk just sent (for incremental updates).
        cumulative_bytes: Total number of bytes uploaded so far.
        total_bytes: Total number of bytes to upload (optional).
    """
    if progress is None:
        return

    # Check if it has an update method (tqdm-like object)
    if hasattr(progress, "update") and callable(getattr(progress, "update", None)):
        # tqdm expects incremental updates
        progress.update(chunk_size)  # type: ignore
    # Check if it's a callable (function)
    elif callable(progress):
        # Try calling with both arguments first (custom callback with total)
        try:
            progress(cumulative_bytes, total_bytes)  # type: ignore
        except TypeError:
            # If that fails, try calling with just incremental bytes (tqdm.update style)
            progress(chunk_size)  # type: ignore


def _order_to_pb(order: Order | None) -> files_pb2.Ordering:
    """Converts order string to protobuf enum."""
    match order:
        case "asc":
            return files_pb2.Ordering.ASCENDING
        case "desc":
            return files_pb2.Ordering.DESCENDING
        case _:
            return files_pb2.Ordering.ASCENDING


def _sort_by_to_pb(sort_by: SortBy | None) -> files_pb2.FilesSortBy:
    """Converts sort_by string to protobuf enum."""
    match sort_by:
        case "created_at":
            return files_pb2.FilesSortBy.FILES_SORT_BY_CREATED_AT
        case "filename":
            return files_pb2.FilesSortBy.FILES_SORT_BY_FILENAME
        case "size":
            return files_pb2.FilesSortBy.FILES_SORT_BY_SIZE
        case _:
            return files_pb2.FilesSortBy.FILES_SORT_BY_CREATED_AT


def _chunk_file_data(
    filename: str,
    data: bytes,
    progress: ProgressCallback = None,
    expires_after: Optional[Union[datetime.timedelta, int]] = None,
) -> Iterator[files_pb2.UploadFileChunk]:
    """Generator that yields file upload chunks.

    First yields the initialization chunk with metadata, then yields data chunks.

    Args:
        filename: Name of the file being uploaded.
        data: The file data as bytes.
        progress: Optional progress callback or tqdm-like object.
        expires_after: Optional expiration for the file (timedelta or int seconds).

    Yields:
        UploadFileChunk messages containing either init metadata or data.
    """
    # First chunk: initialization with metadata
    yield files_pb2.UploadFileChunk(
        init=files_pb2.UploadFileInit(
            name=filename,
            expires_after=_expires_after_to_seconds(expires_after),
        )
    )

    total_bytes = len(data)
    bytes_uploaded = 0

    # Subsequent chunks: file data
    for i in range(0, len(data), _CHUNK_SIZE):
        chunk_data = data[i : i + _CHUNK_SIZE]
        chunk_size = len(chunk_data)
        bytes_uploaded += chunk_size

        yield files_pb2.UploadFileChunk(data=chunk_data)

        _invoke_progress(progress, chunk_size, bytes_uploaded, total_bytes)


def _chunk_file_from_path(
    file_path: str,
    progress: ProgressCallback = None,
    expires_after: Optional[Union[datetime.timedelta, int]] = None,
) -> Iterator[files_pb2.UploadFileChunk]:
    """Generator that yields file upload chunks by streaming from disk.

    This method reads the file in chunks rather than loading it entirely into memory,
    making it suitable for large files.

    Args:
        file_path: Path to the file to upload.
        progress: Optional progress callback or tqdm-like object.
        expires_after: Optional expiration for the file (timedelta or int seconds).

    Yields:
        UploadFileChunk messages containing either init metadata or data.
    """
    filename = os.path.basename(file_path)
    total_bytes = os.path.getsize(file_path)
    bytes_uploaded = 0

    # First chunk: initialization with metadata
    yield files_pb2.UploadFileChunk(
        init=files_pb2.UploadFileInit(
            name=filename,
            expires_after=_expires_after_to_seconds(expires_after),
        )
    )

    # Subsequent chunks: stream file data from disk
    with open(file_path, "rb") as f:
        while chunk_data := f.read(_CHUNK_SIZE):
            chunk_size = len(chunk_data)
            bytes_uploaded += chunk_size

            yield files_pb2.UploadFileChunk(data=chunk_data)

            _invoke_progress(progress, chunk_size, bytes_uploaded, total_bytes)


def _chunk_file_from_fileobj(
    file_obj: BinaryIO,
    filename: str,
    progress: ProgressCallback = None,
    expires_after: Optional[Union[datetime.timedelta, int]] = None,
) -> Iterator[files_pb2.UploadFileChunk]:
    """Generator that yields file upload chunks from a file-like object.

    Args:
        file_obj: Binary file-like object to read from.
        filename: Name to use for the uploaded file.
        progress: Optional progress callback or tqdm-like object.
        expires_after: Optional expiration for the file (timedelta or int seconds).

    Yields:
        UploadFileChunk messages containing either init metadata or data.
    """
    # Try to determine total size if possible
    total_bytes = None
    bytes_uploaded = 0
    try:
        current_pos = file_obj.tell()
        file_obj.seek(0, 2)  # Seek to end
        total_bytes = file_obj.tell()
        file_obj.seek(current_pos)  # Return to original position
    except (OSError, AttributeError):
        # Not all file objects support seek/tell (e.g., streams)
        pass

    # First chunk: initialization with metadata
    yield files_pb2.UploadFileChunk(
        init=files_pb2.UploadFileInit(
            name=filename,
            expires_after=_expires_after_to_seconds(expires_after),
        )
    )

    # Stream file data from file object
    while chunk_data := file_obj.read(_CHUNK_SIZE):
        chunk_size = len(chunk_data)
        bytes_uploaded += chunk_size

        yield files_pb2.UploadFileChunk(data=chunk_data)

        _invoke_progress(progress, chunk_size, bytes_uploaded, total_bytes)


# Async versions for AsyncClient


async def _async_chunk_file_data(
    filename: str,
    data: bytes,
    progress: ProgressCallback = None,
    expires_after: Optional[Union[datetime.timedelta, int]] = None,
) -> AsyncIterator[files_pb2.UploadFileChunk]:
    """Async generator that yields file upload chunks.

    First yields the initialization chunk with metadata, then yields data chunks.

    Args:
        filename: Name of the file being uploaded.
        data: The file data as bytes.
        progress: Optional progress callback or tqdm-like object.
        expires_after: Optional expiration for the file (timedelta or int seconds).

    Yields:
        UploadFileChunk messages containing either init metadata or data.
    """
    # First chunk: initialization with metadata
    yield files_pb2.UploadFileChunk(
        init=files_pb2.UploadFileInit(
            name=filename,
            expires_after=_expires_after_to_seconds(expires_after),
        )
    )

    total_bytes = len(data)
    bytes_uploaded = 0

    # Subsequent chunks: file data
    for i in range(0, len(data), _CHUNK_SIZE):
        chunk_data = data[i : i + _CHUNK_SIZE]
        chunk_size = len(chunk_data)
        bytes_uploaded += chunk_size

        yield files_pb2.UploadFileChunk(data=chunk_data)

        _invoke_progress(progress, chunk_size, bytes_uploaded, total_bytes)


async def _async_chunk_file_from_path(
    file_path: str,
    progress: ProgressCallback = None,
    expires_after: Optional[Union[datetime.timedelta, int]] = None,
) -> AsyncIterator[files_pb2.UploadFileChunk]:
    """Async generator that yields file upload chunks by streaming from disk.

    This method reads the file in chunks using asyncio to avoid blocking the event loop,
    making it suitable for large files in async contexts.

    Args:
        file_path: Path to the file to upload.
        progress: Optional progress callback or tqdm-like object.
        expires_after: Optional expiration for the file (timedelta or int seconds).

    Yields:
        UploadFileChunk messages containing either init metadata or data.
    """
    filename = os.path.basename(file_path)
    total_bytes = os.path.getsize(file_path)
    bytes_uploaded = 0

    # First chunk: initialization with metadata
    yield files_pb2.UploadFileChunk(
        init=files_pb2.UploadFileInit(
            name=filename,
            expires_after=_expires_after_to_seconds(expires_after),
        )
    )

    # Use asyncio to read file without blocking
    loop = asyncio.get_event_loop()

    def read_chunk(f):
        return f.read(_CHUNK_SIZE)

    with open(file_path, "rb") as f:
        while True:
            # Read chunk in executor to avoid blocking event loop
            chunk_data = await loop.run_in_executor(None, read_chunk, f)
            if not chunk_data:
                break

            chunk_size = len(chunk_data)
            bytes_uploaded += chunk_size

            yield files_pb2.UploadFileChunk(data=chunk_data)

            _invoke_progress(progress, chunk_size, bytes_uploaded, total_bytes)


async def _async_chunk_file_from_fileobj(
    file_obj: BinaryIO,
    filename: str,
    progress: ProgressCallback = None,
    expires_after: Optional[Union[datetime.timedelta, int]] = None,
) -> AsyncIterator[files_pb2.UploadFileChunk]:
    """Async generator that yields file upload chunks from a file-like object.

    Args:
        file_obj: Binary file-like object to read from.
        filename: Name to use for the uploaded file.
        progress: Optional progress callback or tqdm-like object.
        expires_after: Optional expiration for the file (timedelta or int seconds).

    Yields:
        UploadFileChunk messages containing either init metadata or data.
    """
    # Try to determine total size if possible
    total_bytes = None
    bytes_uploaded = 0
    try:
        current_pos = file_obj.tell()
        file_obj.seek(0, 2)  # Seek to end
        total_bytes = file_obj.tell()
        file_obj.seek(current_pos)  # Return to original position
    except (OSError, AttributeError):
        # Not all file objects support seek/tell (e.g., streams)
        pass

    # First chunk: initialization with metadata
    yield files_pb2.UploadFileChunk(
        init=files_pb2.UploadFileInit(
            name=filename,
            expires_after=_expires_after_to_seconds(expires_after),
        )
    )

    # Use asyncio to read file without blocking
    loop = asyncio.get_event_loop()

    def read_chunk():
        return file_obj.read(_CHUNK_SIZE)

    # Stream file data from file object
    while True:
        chunk_data = await loop.run_in_executor(None, read_chunk)
        if not chunk_data:
            break

        chunk_size = len(chunk_data)
        bytes_uploaded += chunk_size

        yield files_pb2.UploadFileChunk(data=chunk_data)

        _invoke_progress(progress, chunk_size, bytes_uploaded, total_bytes)
