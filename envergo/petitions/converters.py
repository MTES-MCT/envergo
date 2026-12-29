class DossierNumberConverter:
    """Match a « Démarche numérique » dossier number, optionally split by a dash.

    Both `12345678` and `1234-5678` resolve to the integer 12345678.
    Reversed urls use the plain digits form.
    """

    regex = r"\d+(?:-\d+)?"

    def to_python(self, value):
        return int(value.replace("-", ""))

    def to_url(self, value):
        return str(value)
