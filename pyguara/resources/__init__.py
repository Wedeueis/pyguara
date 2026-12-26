"""Resource management subsystem.

Handles loading, caching, and lifecycle of game resources including
textures, audio clips, atlases, and other assets.
"""

from pyguara.resources.blob import BlobResource, TextResource
from pyguara.resources.data import DataResource
from pyguara.resources.exceptions import (
    AmbiguousResourceError,
    InvalidMetadataError,
    ResourceError,
    ResourceLoadError,
)
from pyguara.resources.font import Font, FontLoader
from pyguara.resources.loader import IMetaAwareLoader, IResourceLoader
from pyguara.resources.loaders.blob_loader import BlobLoader, TextLoader
from pyguara.resources.loaders.data_loader import JsonLoader
from pyguara.resources.manager import ResourceManager
from pyguara.resources.meta import (
    AssetMeta,
    AudioMeta,
    MetaLoader,
    SpritesheetMeta,
    TextureMeta,
    get_meta_loader,
)
from pyguara.resources.section import DataError, DataSection
from pyguara.resources.types import AudioClip, Resource, Texture

__all__ = [
    "AmbiguousResourceError",
    "AssetMeta",
    "AudioClip",
    "AudioMeta",
    "BlobLoader",
    "BlobResource",
    "DataError",
    "DataResource",
    "DataSection",
    "Font",
    "FontLoader",
    "IMetaAwareLoader",
    "IResourceLoader",
    "InvalidMetadataError",
    "JsonLoader",
    "MetaLoader",
    "Resource",
    "ResourceError",
    "ResourceLoadError",
    "ResourceManager",
    "SpritesheetMeta",
    "TextLoader",
    "TextResource",
    "Texture",
    "TextureMeta",
    "get_meta_loader",
]
