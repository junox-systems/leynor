import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.brands.models import Brand, BrandFont
from apps.orgs.models import Membership, Organization, Role
from apps.orgs.rbac import assign_user
from apps.users.models import User


@pytest.fixture
def brand_env(db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    user = User.objects.create_user(username="fontuser", email="f@example.com", password="pw")
    org = Organization.objects.create(name="Font Org")
    role, _ = Role.objects.get_or_create(name="owner")
    m = Membership.objects.create(organization=org, user=user)
    assign_user(m, role)
    brand = Brand.objects.create(organization=org, name="TypeBrand")
    return {"user": user, "org": org, "brand": brand}


@pytest.mark.django_db
def test_brand_font_max_three_and_extension(brand_env):
    brand = brand_env["brand"]
    org = brand_env["org"]
    for i in range(3):
        f = BrandFont(
            organization=org,
            brand=brand,
            name=f"Font {i}",
            family=f"Family{i}",
            file=SimpleUploadedFile(f"f{i}.woff2", b"wOF2data"),
        )
        f.full_clean()
        f.save()

    fourth = BrandFont(
        organization=org,
        brand=brand,
        name="Font 4",
        family="Family4",
        file=SimpleUploadedFile("f4.woff2", b"wOF2data"),
    )
    with pytest.raises(ValidationError):
        fourth.full_clean()

    bad_ext = BrandFont(
        organization=org,
        brand=None,
        name="Bad",
        family="Bad",
        file=SimpleUploadedFile("bad.exe", b"nope"),
    )
    with pytest.raises(ValidationError):
        bad_ext.full_clean()


@pytest.mark.django_db
def test_brand_font_upload_and_delete_views(client, brand_env):
    client.force_login(brand_env["user"])
    brand = brand_env["brand"]
    url = reverse("brand_detail", args=[brand.pk])
    res = client.post(
        url,
        {
            "action": "font",
            "file": SimpleUploadedFile("SchibstedGrotesk-VariableFont_wght.ttf", b"not-sfnt"),
        },
    )
    assert res.status_code == 302
    assert BrandFont.objects.filter(brand=brand).count() == 1
    font = BrandFont.objects.get(brand=brand)
    assert font.family == "Schibsted Grotesk"
    assert font.name == "Schibsted Grotesk"
    assert font.style == BrandFont.Style.NORMAL

    del_res = client.post(reverse("brand_font_delete", args=[brand.pk, font.pk]))
    assert del_res.status_code == 302
    assert BrandFont.objects.filter(brand=brand).count() == 0
