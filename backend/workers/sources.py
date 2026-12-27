from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional
import logging

import httpx

from shared.config import get_settings
from workers.public_http import FetchError, FetchTooLarge, fetch_to_file

logger = logging.getLogger(__name__)


class SourceFileTooLarge(Exception):
    """The source file is above MAX_FILE_SIZE_MB. Permanent: retrying cannot make it smaller."""

    def __init__(self, max_mb: int):
        self.max_mb = max_mb
        super().__init__(f"File exceeds maximum size of {max_mb}MB")


# Chunk size of the provider downloads: bounds the memory held per request
DOWNLOAD_CHUNK_BYTES = 4 * 1024 * 1024


class _LimitedWriter:
    """File wrapper that refuses to write past `max_bytes` (counts bytes as they land on disk)."""

    def __init__(self, fh, max_bytes: int, max_mb: int):
        self._fh = fh
        self._max_bytes = max_bytes
        self._max_mb = max_mb
        self.written = 0

    def write(self, data) -> int:
        self.written += len(data)
        if self.written > self._max_bytes:
            raise SourceFileTooLarge(self._max_mb)
        return self._fh.write(data)

    def flush(self):
        self._fh.flush()


class SourceHandler(ABC):
    """Abstract base class for source handlers"""

    @abstractmethod
    async def download(self, source: str, temp_path: Path, **kwargs) -> Path:
        """Download file and return local path"""
        pass

    @abstractmethod
    def validate(self, source: str, **kwargs) -> bool:
        """Validate if source is accessible"""
        pass


class FileHandler(SourceHandler):
    """Handler for uploaded files"""

    async def download(self, source: str, temp_path: Path, **kwargs) -> Path:
        """File is already local, just return the path"""
        file_path = Path(source)
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {source}")
        return file_path

    def validate(self, source: str, **kwargs) -> bool:
        """Validate file exists and is readable"""
        try:
            file_path = Path(source)
            return file_path.exists() and file_path.is_file()
        except Exception as e:
            logger.error(f"File validation failed: {e}")
            return False


class URLHandler(SourceHandler):
    """Handler for URL downloads"""

    async def download(self, source: str, temp_path: Path, **kwargs) -> Path:
        """Download file from URL"""
        logger.info(f"Downloading from URL: {source}")

        # Create temp directory
        temp_path.mkdir(parents=True, exist_ok=True)

        # Extract filename from URL or use default
        filename = source.split('/')[-1].split('?')[0] or 'downloaded_file'
        if filename in ('.', '..'):
            filename = 'downloaded_file'
        if '.' not in filename:
            filename += '.pdf'  # Default extension

        file_path = temp_path / filename
        max_bytes = get_settings().max_file_size_mb * 1024 * 1024

        try:
            downloaded = await fetch_to_file(source, file_path, lambda response: max_bytes)
        except FetchTooLarge:
            raise SourceFileTooLarge(get_settings().max_file_size_mb)
        except Exception as e:
            error = (e.__cause__ or e) if isinstance(e, FetchError) else e
            if isinstance(error, httpx.HTTPError):
                logger.error(f"HTTP error downloading file: {error}")
                raise Exception(f"Failed to download from URL: {error}")
            logger.error(f"Error downloading file: {error}")
            raise Exception(f"Download failed: {error}")

        logger.info(f"Downloaded {downloaded} bytes to {file_path}")
        return file_path

    def validate(self, source: str, **kwargs) -> bool:
        """Validate URL format"""
        try:
            # Basic URL validation
            return source.startswith(('http://', 'https://'))
        except Exception:
            return False


class GoogleDriveHandler(SourceHandler):
    """Handler for Google Drive files"""

    async def download(self, source: str, temp_path: Path, **kwargs) -> Path:
        """Download file from Google Drive"""
        auth_token = kwargs.get('auth_token')
        if not auth_token:
            raise ValueError("auth_token is required for Google Drive")

        logger.info(f"Downloading from Google Drive: {source}")

        # Create temp directory
        temp_path.mkdir(parents=True, exist_ok=True)
        file_path = temp_path / f"gdrive_{source}"
        max_mb = get_settings().max_file_size_mb
        max_bytes = max_mb * 1024 * 1024

        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
            from googleapiclient.http import MediaIoBaseDownload

            # Create credentials from token
            creds = Credentials(token=auth_token)

            # Build Drive service
            service = build('drive', 'v3', credentials=creds)

            # Fail fast on the declared size (absent for Google-native documents)
            declared = service.files().get(fileId=source, fields='size').execute().get('size')
            if declared is not None and int(declared) > max_bytes:
                raise SourceFileTooLarge(max_mb)

            # Stream to disk chunk by chunk; the writer aborts once the limit is crossed
            request = service.files().get_media(fileId=source)
            with open(file_path, 'wb') as f:
                downloader = MediaIoBaseDownload(
                    _LimitedWriter(f, max_bytes, max_mb), request, chunksize=DOWNLOAD_CHUNK_BYTES)
                done = False
                while not done:
                    status, done = downloader.next_chunk()
                    if status:
                        logger.info(f"Download progress: {int(status.progress() * 100)}%")

            logger.info(f"Downloaded from Google Drive to {file_path}")
            return file_path

        except SourceFileTooLarge:
            file_path.unlink(missing_ok=True)
            raise
        except Exception as e:
            file_path.unlink(missing_ok=True)
            logger.error(f"Google Drive download failed: {e}")
            raise Exception(f"Failed to download from Google Drive: {str(e)}")

    def validate(self, source: str, **kwargs) -> bool:
        """Validate Google Drive file ID"""
        auth_token = kwargs.get('auth_token')
        if not auth_token:
            return False

        try:
            # Basic validation: file ID should be alphanumeric
            return bool(source and len(source) > 10)
        except Exception:
            return False


class DropboxHandler(SourceHandler):
    """Handler for Dropbox files"""

    async def download(self, source: str, temp_path: Path, **kwargs) -> Path:
        """Download file from Dropbox"""
        auth_token = kwargs.get('auth_token')
        if not auth_token:
            raise ValueError("auth_token is required for Dropbox")

        logger.info(f"Downloading from Dropbox: {source}")

        # Create temp directory
        temp_path.mkdir(parents=True, exist_ok=True)
        filename = source.split('/')[-1] or 'dropbox_file'
        file_path = temp_path / filename
        max_mb = get_settings().max_file_size_mb
        max_bytes = max_mb * 1024 * 1024

        try:
            import dropbox

            # Create Dropbox client
            dbx = dropbox.Dropbox(auth_token)

            # The body is streamed (the SDK does not read it until asked)
            metadata, response = dbx.files_download(source)
            try:
                declared = getattr(metadata, 'size', None)
                if declared is not None and declared > max_bytes:
                    raise SourceFileTooLarge(max_mb)

                with open(file_path, 'wb') as f:
                    writer = _LimitedWriter(f, max_bytes, max_mb)
                    for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                        writer.write(chunk)
            finally:
                response.close()

            logger.info(f"Downloaded from Dropbox to {file_path}")
            return file_path

        except SourceFileTooLarge:
            file_path.unlink(missing_ok=True)
            raise
        except Exception as e:
            file_path.unlink(missing_ok=True)
            logger.error(f"Dropbox download failed: {e}")
            raise Exception(f"Failed to download from Dropbox: {str(e)}")

    def validate(self, source: str, **kwargs) -> bool:
        """Validate Dropbox path"""
        auth_token = kwargs.get('auth_token')
        if not auth_token:
            return False

        try:
            # Basic validation: path should start with /
            return source.startswith('/')
        except Exception:
            return False


def get_source_handler(source_type: str) -> SourceHandler:
    """Get appropriate source handler based on type"""
    handlers = {
        'file': FileHandler(),
        'url': URLHandler(),
        'gdrive': GoogleDriveHandler(),
        'dropbox': DropboxHandler(),
    }

    handler = handlers.get(source_type)
    if not handler:
        raise ValueError(f"Unknown source type: {source_type}")

    return handler
