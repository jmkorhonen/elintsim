# Contributing to ELINTsim

Contributions that improve transparency, reproducibility, source quality, or
the educational value of the models are welcome.

## Development setup

The core calculator requires Python 3.10 or newer and has no third-party
runtime dependency.

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
node --check web/app.js
```

Optional terrain coverage support can be installed with:

```powershell
python -m pip install -e ".[geo]"
```

Serve the dashboard locally from the repository root:

```powershell
python -m http.server 8000
```

Then open `http://localhost:8000/web/`.

## Adding an emitter or sensor profile

Every profile contribution should:

1. Prefer primary sources such as manufacturer datasheets, standards,
   regulatory filings, government publications, or archived manuals.
2. Put published values only in `published_envelope` or `published_specs`.
3. Put inferred antenna gain, bandwidth, activity, detector threshold, noise
   figure, or EIRP values in modelling defaults or scenario fields.
4. Explain each material inference in `modelling_notes`.
5. Include a confidence label that distinguishes published facts from
   assumptions.
6. Avoid classified, leaked, access-controlled, personal, or operationally
   sensitive information.
7. Add a runnable scenario when the profile should appear in the dashboard.

Do not convert a communications range or radar target-detection range directly
into receiver sensitivity or transmitter EIRP without documenting the model
and uncertainty. Public availability alone does not make a source authoritative.

## Pull requests

Keep changes focused and describe:

- what changed;
- which values are published and which are inferred;
- the sources supporting published claims;
- tests or browser checks performed; and
- known modelling limitations.

Run the complete test suite before submitting. Changes to browser calculations
should also be checked interactively with unequal sensor distances.

By contributing, you agree that your original contribution is licensed under
the repository's MIT License. Third-party material remains under its original
terms and must not be copied into the repository without permission.
