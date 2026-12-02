from market_streaming.progress import Progress


def test_progress_maps_rows_rate_duration_and_lag():
    batch = Progress.from_spark({
        "batchId": 8,
        "numInputRows": 20,
        "inputRowsPerSecond": 3.5,
        "processedRowsPerSecond": 4.25,
        "durationMs": {"triggerExecution": 90, "addBatch": 75},
        "sources": [{
            "description": "KafkaV2[Subscribe[shipments.events]]",
            "latestOffset": {"shipments.events": {"0": 12, "1": 19}},
            "endOffset": {"shipments.events": {"0": 10, "1": 12}},
        }],
        "observedMetrics": {"message_validation": {"malformed_rows": 2}},
    })

    assert batch == Progress(
        batch_id=8,
        input_rows=20,
        input_rows_per_second=3.5,
        processed_rows_per_second=4.25,
        batch_duration_ms=90,
        kafka_lag=9,
        malformed_rows=2,
    )
