"""Account settings scoped to a source, with compatibility for existing Pixiv data."""


class SourceAccountConfig:
    def __init__(self, config, source_id):
        self.config = config
        self.source_id = source_id

    def get(self, key, default=None):
        if self.source_id == "pixiv" or key == "proxy":
            return self.config.get(key, default)
        accounts = self.config.get("source_accounts", {}) or {}
        return (accounts.get(self.source_id, {}) or {}).get(key, default)

    def set(self, key, value, auto_save=True):
        if self.source_id == "pixiv" or key == "proxy":
            self.config.set(key, value, auto_save=auto_save)
            return
        accounts = dict(self.config.get("source_accounts", {}) or {})
        account = dict(accounts.get(self.source_id, {}) or {})
        account[key] = value
        accounts[self.source_id] = account
        self.config.set("source_accounts", accounts, auto_save=auto_save)
