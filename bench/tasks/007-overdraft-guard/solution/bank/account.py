class InsufficientFunds(Exception):
    """Raised when a withdrawal exceeds the balance."""


class Account:
    def __init__(self, owner: str, balance: float = 0.0):
        self.owner = owner
        self.balance = balance

    def deposit(self, amount: float) -> float:
        if amount <= 0:
            raise ValueError("deposit amount must be positive")
        self.balance += amount
        return self.balance

    def withdraw(self, amount: float) -> float:
        if amount <= 0:
            raise ValueError("withdraw amount must be positive")
        if amount > self.balance:
            raise InsufficientFunds(f"cannot withdraw {amount}; balance is {self.balance}")
        self.balance -= amount
        return self.balance
