"""Shared local CSV responses for review, ledger and report exports."""

from flask import Response


def csv_attachment(out, name):
    return Response(
        out.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={name}.csv"},
    )
