from .base import (
    BaseSourceProvider,
    FeedMode,
    FeedResult,
    NormalizedWork,
    ProviderError,
    UnavailableIllustError,
    UnsupportedCapabilityError,
)

__all__ = [
    "BaseSourceProvider",
    "FeedMode",
    "FeedResult",
    "NormalizedWork",
    "ProviderError",
    "UnavailableIllustError",
    "UnsupportedCapabilityError",
    "ProviderRegistry",
    "create_default_registry",
]


def __getattr__(name):
    # Imported lazily so that low-level modules (pixiv_client, providers.base)
    # can import providers.* without triggering the registry -> PixivProvider
    # -> pixiv_client import cycle.
    if name in ("ProviderRegistry", "create_default_registry"):
        from . import registry

        return getattr(registry, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
