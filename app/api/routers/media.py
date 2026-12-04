from io import BytesIO
from typing import Annotated

from fastapi import APIRouter, Form, Response, UploadFile, status
from PIL import Image, ImageOps

from app.api.cabinet_schemas import Id
from app.api.deps import Access
from app.api.profile_schemas import MediaOut
from app.api.routers.profiles import ProfilesDep, media_out
from app.domain.entities import MediaFile, MediaKind
from app.domain.errors import Unprocessable

router = APIRouter(prefix="/media")
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000


@router.post("/upload", status_code=status.HTTP_201_CREATED)
def upload(file: UploadFile, kind: Annotated[MediaKind, Form()], access: Access) -> MediaOut:
    content = file.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise Unprocessable("Размер изображения превышает 10 МБ")
    try:
        with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > MAX_PIXELS or getattr(source, "is_animated", False):
                raise Unprocessable("Загрузите статичное изображение до 20 мегапикселей")
            transposed = ImageOps.exif_transpose(source)
            mode = "RGBA" if transposed.has_transparency_data else "RGB"
            image = transposed.convert(mode)
            width, height = image.size
            output = BytesIO()
            image.save(output, format="WEBP", quality=85)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise Unprocessable("Загрузите корректное изображение JPEG, PNG или WebP") from error

    media = MediaFile(user_id=access.user.id, kind=kind, width=width, height=height, content=output.getvalue())
    access.session.add(media)
    access.session.commit()
    return media_out(media)


@router.get("/{media_id}", response_class=Response)
def read(media_id: Id, profiles: ProfilesDep) -> Response:
    media = profiles.media(media_id)
    return Response(
        content=media.content,
        media_type="image/webp",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
