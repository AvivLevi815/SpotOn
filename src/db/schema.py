TRANSACTION_COLUMNS = [
    "project_id",
    "phase_id",
    "phase_confidence",
    "transaction_id",
    "date",
    "original_amount",
    "original_currency",
    "charged_amount",
    "charged_currency",
    "business_name",
    "is_cash",
    "import_id",
    "credit_card_enum",
    "source_row_number",
]

IMPORT_COLUMNS = [
    "import_id",
    "provider_id",
    "statement_period",
    "raw_file",
    "imported_at",
    "status",
    "error_message",
    "superseded_by",
    "deleted_at",
]

PROJECT_COLUMNS = [
    "project_id",
    "name",
    "start_date",
    "end_date",
]

PHASE_COLUMNS = [
    "phase_id",
    "project_id",
    "name",
    "start_date",
    "end_date",
]

OVERRIDE_COLUMNS = [
    "provider_id",
    "statement_period",
    "source_row_number",
    "project_id",
    "phase_id",
    "created_at",
    "note",
]

AMOUNT_OVERRIDE_COLUMNS = [
    "provider_id",
    "statement_period",
    "source_row_number",
    "charged_amount",
    "charged_currency",
    "note",
    "created_at",
]
