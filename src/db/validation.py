import math
from datetime import date, datetime


class TransactionValidationError(ValueError):
    pass


def validate_parsed_rows(rows: list[dict]) -> None:
    """
    Deliberately narrow validity check for this iteration: a parser's
    output is valid only if every row satisfies these required-field/type
    constraints. A non-empty raw file that parses to zero rows is also
    invalid — a parser that fails to find a matching header row today
    silently returns [], which would otherwise look like a successful,
    empty import.
    """

    if not rows:
        raise TransactionValidationError("Parser produced zero transactions")

    for index, row in enumerate(rows):
        _require(
            isinstance(row.get("date"), (datetime, date)),
            index, "date", "must be a date/datetime",
        )
        _require(
            _is_finite_number(row.get("original_amount")),
            index, "original_amount", "must be a non-null numeric value",
        )
        _require(
            _is_finite_number(row.get("charged_amount")),
            index, "charged_amount", "must be a non-null numeric value",
        )
        _require(
            _is_non_empty_str(row.get("original_currency")),
            index, "original_currency", "must be a non-empty string",
        )
        _require(
            _is_non_empty_str(row.get("charged_currency")),
            index, "charged_currency", "must be a non-empty string",
        )
        _require(
            _is_non_empty_str(row.get("business_name")),
            index, "business_name", "must be a non-empty string",
        )
        _require(
            isinstance(row.get("is_cash"), bool),
            index, "is_cash", "must be a bool",
        )
        _require(
            isinstance(row.get("source_row_number"), int)
            and not isinstance(row.get("source_row_number"), bool)
            and row["source_row_number"] > 0,
            index, "source_row_number", "must be a positive int",
        )


def _is_finite_number(value) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return not math.isnan(value)


def _is_non_empty_str(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _require(condition: bool, row_index: int, field: str, message: str) -> None:
    if not condition:
        raise TransactionValidationError(f"row {row_index}: {field} {message}")
