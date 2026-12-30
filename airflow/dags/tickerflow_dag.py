import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from airflow.operators.python import PythonOperator
from airflow.utils.trigger_rule import TriggerRule

from airflow import DAG
from tickerflow.config import DEFAULT_SYMBOLS, load_settings, parse_symbols
from tickerflow.extract import fetch_quote_with_fallback, save_to_parquet
from tickerflow.load import load_to_postgres
from tickerflow.quality import run_quality_checks
from tickerflow.transform import get_pnl_report

logger = logging.getLogger(__name__)

# Configured at DAG parse time; set TICKERFLOW_SYMBOLS="AAPL,MSFT,AMD,..." to change it.
SYMBOLS = parse_symbols(os.environ.get("TICKERFLOW_SYMBOLS", DEFAULT_SYMBOLS))
FAILURE_LOG = Path(__file__).resolve().parent.parent / "logs" / "failures.jsonl"
# All-or-nothing per run: a partial fetch must not publish a P&L over a
# subset of the portfolio. Adding a symbol here is the deliberate way to
# change that, not deleting a fetch task.
MIN_QUOTES = len(SYMBOLS)


def record_failure(context):
    """Append one JSON line per failed attempt so failures outlive the Airflow UI."""
    ti = context.get("task_instance")
    record = {
        "dag_id": context["dag"].dag_id,
        "task_id": ti.task_id if ti else None,
        "run_id": context.get("run_id"),
        "try_number": ti.try_number if ti else None,
        "exception": str(context.get("exception")),
        "logged_at": datetime.now(timezone.utc).isoformat(),
    }
    FAILURE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with FAILURE_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    logger.error("task failed: %s", json.dumps(record))


def fetch_and_save(symbol: str):
    settings = load_settings()  # read at run time, never at DAG parse time
    quote = fetch_quote_with_fallback(symbol, settings.api_key)
    if not quote:
        return None  # genuine failure — nothing to save, XCom gets None
    quote["symbol_requested"] = symbol
    quote["fetched_at"] = datetime.now(timezone.utc).isoformat()
    return save_to_parquet([quote])


def load_to_postgres_wrapper(**context):
    task_ids = [f"fetch_quote_{s}" for s in SYMBOLS]
    paths = [p for p in context["ti"].xcom_pull(task_ids=task_ids) if p]
    if len(paths) < MIN_QUOTES:
        raise ValueError(
            f"only {len(paths)} of {len(SYMBOLS)} symbols landed this run "
            f"({task_ids}) — refusing to publish a P&L over partial data"
        )

    db_url = load_settings().db_url
    rows = sum(load_to_postgres(path, db_url) for path in paths)
    logger.info("run summary: files_loaded=%d rows_loaded=%d", len(paths), rows)
    return rows


def quality_check_wrapper(**context):
    task_ids = [f"fetch_quote_{s}" for s in SYMBOLS]
    paths = [p for p in context["ti"].xcom_pull(task_ids=task_ids) if p]
    results = run_quality_checks(
        load_settings().db_url,
        expected_symbols=SYMBOLS,
        landed_files=paths,
    )
    logger.info("run summary: quality_passed=%d/%d", sum(r.passed for r in results), len(results))
    return len(results)


def pnl_report(**context):
    df = get_pnl_report(load_settings().db_url)
    logger.info("run summary: pnl_positions=%d", len(df))
    print(df)
    return len(df)


with DAG(
    dag_id="tickerflow_dag",
    start_date=datetime(2026, 8, 7),
    schedule="0 */6 * * *",
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 2,
        "retry_delay": timedelta(minutes=2),
        "on_failure_callback": record_failure,
    },
) as dag:

    fetch_tasks = [
        PythonOperator(
            task_id=f"fetch_quote_{symbol}",
            python_callable=fetch_and_save,
            op_kwargs={"symbol": symbol},
        )
        for symbol in SYMBOLS
    ]

    postgres = PythonOperator(
        task_id="load_to_postgres",
        python_callable=load_to_postgres_wrapper,
        trigger_rule=TriggerRule.ALL_DONE,
    )

    quality = PythonOperator(
        task_id="quality_check",
        python_callable=quality_check_wrapper,
    )

    transform = PythonOperator(
        task_id="get_pnl_report",
        python_callable=pnl_report,
    )

    fetch_tasks >> postgres >> quality >> transform
