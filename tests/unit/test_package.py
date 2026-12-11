from importlib.metadata import version

import litellm_plus_plugins


def test_version_matches_installed_metadata() -> None:
    assert litellm_plus_plugins.__version__ == version("litellm-plus-plugins")
