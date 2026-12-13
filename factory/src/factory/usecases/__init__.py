"""Use cases: what a person (or the worker) can ask the factory to do, one object per intention.

They hold the rules; the web server, the CLI and the worker only translate their own input into a call and their own output out of the result.
Nothing here knows about HTTP: failures are raised as the small errors of ``errors`` and each adapter decides how to show them."""
