from typing import Dict, List, Optional

from .base import BaseSourceProvider
from .pixiv_provider import PixivProvider
from .atfbooru_provider import ATFBooruProvider


class ProviderRegistry:
    """Registry of active image site providers."""

    def __init__(self):
        self._providers: Dict[str, BaseSourceProvider] = {}

    def register(self, provider: BaseSourceProvider):
        if not provider.source_id:
            raise ValueError("Provider 必须定义 source_id")
        self._providers[provider.source_id] = provider

    def get(self, source_id: str) -> Optional[BaseSourceProvider]:
        return self._providers.get(source_id)

    def list_all(self) -> List[BaseSourceProvider]:
        return list(self._providers.values())

    def set_proxy_all(self, proxy: str):
        for p in self._providers.values():
            p.set_proxy(proxy)


def create_default_registry(proxy: str = "", config=None) -> ProviderRegistry:
    """Create the default provider registry.

    后续添加新网站时，只需在此处注册新的 Provider 实例即可：
        # from .danbooru_provider import DanbooruProvider
        # registry.register(DanbooruProvider(proxy=proxy, config=config))

    ``config`` 是全局 Config 实例；需要持久化 Cookie / API Key 的站点
    可在构造函数中通过 SourceAccountConfig(config, source_id) 恢复会话。
    """
    registry = ProviderRegistry()
    registry.register(PixivProvider(proxy=proxy, config=config))
    registry.register(ATFBooruProvider(proxy=proxy, config=config))
    return registry
