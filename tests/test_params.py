import pytest

from forex.params import tradebot_params, trade_management_params


def test_tradebot_params_rejects_invalid_adj_SL():
    with pytest.raises(ValueError, match="bogus"):
        tradebot_params(adj_SL="bogus")


def test_trade_management_params_rejects_invalid_strat():
    with pytest.raises(ValueError, match="Invalid strat: bogus"):
        trade_management_params(strat="bogus")


def test_trade_management_params_reports_invalid_preceding_clist_strat():
    with pytest.raises(ValueError,
                       match="Invalid preceding_clist_strat: bogus"):
        trade_management_params(preceding_clist_strat="bogus")
