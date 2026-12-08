from bank import Account

def test_deposit_withdraw():
    a = Account("ada", 10)
    a.deposit(5)
    assert a.withdraw(3) == 12
