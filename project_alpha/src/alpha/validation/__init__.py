"""Historical validation pipeline for Project Alpha.

Provides data caching, backtesting validation, threshold optimization,
and report generation for validating trading strategies against historical data.

Usage::

    from alpha.validation import ValidationPipeline, NiftyDataCache, generate_report

    cache = NiftyDataCache()
    candles = cache.load(start_date=date(2018, 1, 1))

    pipeline = ValidationPipeline()
    report = await pipeline.run(candles=candles)

    md = generate_report(report, fmt="markdown")
    html = generate_report(report, fmt="html")
"""
