"""Blob Assistant — product identity and version (single source of truth)."""

__version__ = "1.3.12"

PRODUCT_NAME = "Blob Assistant"
DEVELOPER = "blobidea.com"
DEVELOPER_URL = "https://blobidea.com"
LICENSE = "MIT"
# GitHub repository used by the installer and the in-app updater (`owner/name`)
DEFAULT_REPO = "siyahkarga/blob-assistant"


def version_info() -> dict:
    from config.settings import settings

    repo = str(settings.get("update.repo", DEFAULT_REPO) or DEFAULT_REPO)
    return {
        "product": PRODUCT_NAME,
        "version": __version__,
        "developer": DEVELOPER,
        "developer_url": DEVELOPER_URL,
        "license": LICENSE,
        "repo": repo,
        "repo_url": f"https://github.com/{repo}",
    }
