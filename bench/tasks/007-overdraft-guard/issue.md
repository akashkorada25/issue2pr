# Prevent overdrafts in Account.withdraw
`withdraw()` lets the balance go negative and accepts negative amounts (which deposits money).
Please:
- raise a new `InsufficientFunds` exception (subclass of `Exception`, importable from `bank`) when the
  amount is larger than the balance, leaving the balance unchanged;
- raise `ValueError` for amounts <= 0, like `deposit()` does.
