import heapq


def optimize_settlements(balances: dict[str, float]) -> list[tuple[str, str, float]]:
    """
    Given a dict of {name: net_balance}, return the minimum list of transactions
    to zero all balances. Positive balance = owed money, negative = owes money.
    Returns list of (payer, receiver, amount).
    """
    creditors: list[tuple[float, str]] = []
    debtors: list[tuple[float, str]] = []

    for name, balance in balances.items():
        if balance > 0.005:
            heapq.heappush(creditors, (-balance, name))
        elif balance < -0.005:
            heapq.heappush(debtors, (balance, name))  # already negative

    transactions = []

    while creditors and debtors:
        credit_amt, creditor = heapq.heappop(creditors)
        credit_amt = -credit_amt

        debt_amt, debtor = heapq.heappop(debtors)
        debt_amt = -debt_amt  # make positive

        settle = min(credit_amt, debt_amt)
        transactions.append((debtor, creditor, round(settle, 2)))

        remaining_credit = credit_amt - settle
        remaining_debt = debt_amt - settle

        if remaining_credit > 0.005:
            heapq.heappush(creditors, (-remaining_credit, creditor))
        if remaining_debt > 0.005:
            heapq.heappush(debtors, (-remaining_debt, debtor))

    return transactions
