_store = None
_provider = None
_settings = None


def configure(store, provider, settings) -> None:
    global _store, _provider, _settings
    _store, _provider, _settings = store, provider, settings


def get_store():
    return _store


def get_provider():
    return _provider


def get_settings():
    return _settings
