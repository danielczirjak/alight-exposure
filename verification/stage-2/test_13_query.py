"""T63: the ecosystem query parameter sent more than once."""
from lib import *


@check("T63", "T6")
def a_repeated_ecosystem_parameter_with_a_bad_value_is_422_whichever_comes_first():
    """"GET /exposures takes one more optional query parameter, ecosystem: only the exposures of packages in that ecosystem. Any other value is 422 validation_failed." """
    wrong = []
    for q in ["ecosystem=heron&ecosystem=npm", "ecosystem=npm&ecosystem=heron", "ecosystem=plain&ecosystem=", "ecosystem=&ecosystem=plain", "ecosystem=wren&limit=5&ecosystem=Wren"]:
        for tok, path in [(OPS, f"/exposures?{q}"), (T1, f"/exposures?{q}"), (OPS, f"/exposures?deployment_id=ghost&{q}")]:
            r = get(path, tok)
            if (r.status, r.code) != (422, "validation_failed"):
                wrong.append(f"{path} as {tok}: {r!r}")
    expect(not wrong, "\n      ".join(wrong))
