"""Run the crypto paper/research modules' deterministic checks in pytest."""
import importlib

import pytest


@pytest.mark.parametrize("module_name", [
    "yarvis_adaptive",
    "yarvis_fast_quotes",
    "yarvis_learning",
    "yarvis_ml_research",
    "yarvis_opportunity",
    "yarvis_patterns",
    "yarvis_research",
    "yarvis_scalp",
    "revolut_lab",
])
def test_research_module_self_test(module_name):
    importlib.import_module(module_name).self_test()


def test_momentum_restore_self_test():
    from revolut_lab import momentum_self_test
    momentum_self_test()
