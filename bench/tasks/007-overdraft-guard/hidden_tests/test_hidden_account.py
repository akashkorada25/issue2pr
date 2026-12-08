import pytest
from bank import Account, InsufficientFunds

def test_overdraft_rejected():
    a = Account("ada", 10)
    with pytest.raises(InsufficientFunds):
        a.withdraw(11)
    assert a.balance == 10

def test_exact_balance_ok():
    assert Account("ada", 10).withdraw(10) == 0

@pytest.mark.parametrize("amt", [0, -5])
def test_non_positive(amt):
    with pytest.raises(ValueError):
        Account("ada", 10).withdraw(amt)

def test_is_exception():
    assert issubclass(InsufficientFunds, Exception)
