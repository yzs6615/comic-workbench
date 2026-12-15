"""Local HTTP backend for the web workbench UI.

The browser front end (``web/``) never re-implements project logic: every route here calls
the same modules the PySide6 workbench uses (``ChapterSession``, ``storage``, ``import_service``,
``library_store``, ``canvas.render_page_layers``). Qt runs offscreen in one worker thread, which
is also the only thread that touches the open project's SQLite connection.
"""
