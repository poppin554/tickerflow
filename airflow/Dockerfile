FROM apache/airflow:3.0.0

COPY requirements.txt /requirements.txt
RUN pip install --no-cache-dir -r /requirements.txt \
    --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.0.0/constraints-3.12.txt"

# Installed separately: yfinance's pins conflict with the Airflow constraints above.
# Known: this pulls cffi 2.x, above snowflake-connector-python's declared ceiling of
# <2.0.0. Declared only - both packages import and run, and nothing here uses Snowflake.
RUN pip install --no-cache-dir yfinance==1.5.2