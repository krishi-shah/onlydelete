from django.db.models import Transform


class Upper(Transform):
    lookup_name = "upper"
