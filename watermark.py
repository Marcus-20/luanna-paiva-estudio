import os
from PIL import Image, ImageEnhance


def prepare_transparent_logo(logo_path: str) -> Image.Image:
    """Carrega a logo da Luanna Paiva e remove o fundo rosado claro tornando-o transparente."""
    img = Image.open(logo_path).convert("RGBA")
    pixels = img.getdata()

    # Amostra a cor do canto superior esquerdo como referência de fundo rosado claro
    bg_r, bg_g, bg_b, _ = pixels[0]
    tolerance = 24

    new_pixels = []
    for r, g, b, a in pixels:
        if (
            abs(r - bg_r) <= tolerance
            and abs(g - bg_g) <= tolerance
            and abs(b - bg_b) <= tolerance
        ):
            new_pixels.append((r, g, b, 0))
        else:
            new_pixels.append((r, g, b, a))

    img.putdata(new_pixels)

    # Corta bordas totalmente transparentes para facilitar o posicionamento
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)

    return img


def set_image_opacity(image: Image.Image, opacity: float) -> Image.Image:
    """Ajusta a opacidade geral de uma imagem RGBA (0.0 a 1.0)."""
    rgba = image.convert("RGBA")
    alpha = rgba.split()[3]
    alpha = ImageEnhance.Brightness(alpha).enhance(opacity)
    rgba.putalpha(alpha)
    return rgba


def process_event_photo(
    source_path: str,
    private_output_path: str,
    public_output_path: str,
    logo_path: str,
    max_preview_width: int = 1000,
) -> dict:
    """
    Salva a foto original intacta na pasta privada e gera uma prévia redimensionada
    com marca d'água repetida em grade + marca central na pasta pública.
    """
    os.makedirs(os.path.dirname(private_output_path), exist_ok=True)
    os.makedirs(os.path.dirname(public_output_path), exist_ok=True)

    original = Image.open(source_path)

    # 1. Salva o arquivo original sem marca d'água na pasta privada
    original.save(private_output_path, quality=95)

    # 2. Prepara a imagem de prévia reduzida
    preview = original.convert("RGBA")
    if preview.width > max_preview_width:
        ratio = max_preview_width / float(preview.width)
        new_height = int(preview.height * ratio)
        preview = preview.resize((max_preview_width, new_height), Image.Resampling.LANCZOS)

    # 3. Carrega e aplica a marca d'água transparente
    logo_base = prepare_transparent_logo(logo_path)

    # Grade repetida em diagonal com baixa opacidade para dificultar cortes/prints
    tile_size = max(110, int(preview.width * 0.16))
    tile_logo = logo_base.copy()
    tile_logo.thumbnail((tile_size, tile_size), Image.Resampling.LANCZOS)
    tile_logo = tile_logo.rotate(-22, expand=True, resample=Image.Resampling.BICUBIC)
    tile_logo = set_image_opacity(tile_logo, 0.24)

    step_x = max(140, tile_logo.width + 65)
    step_y = max(120, tile_logo.height + 55)

    for row_idx, y in enumerate(range(-tile_logo.height, preview.height + tile_logo.height, step_y)):
        offset_x = (step_x // 2) if (row_idx % 2 == 1) else 0
        for x in range(-tile_logo.width + offset_x, preview.width + tile_logo.width, step_x):
            preview.alpha_composite(tile_logo, (x, y))

    # Marca d'água central um pouco mais visível, porém sem bloquear a visualização
    center_size = max(180, int(min(preview.width, preview.height) * 0.34))
    center_logo = logo_base.copy()
    center_logo.thumbnail((center_size, center_size), Image.Resampling.LANCZOS)
    center_logo = set_image_opacity(center_logo, 0.38)

    center_x = (preview.width - center_logo.width) // 2
    center_y = (preview.height - center_logo.height) // 2
    preview.alpha_composite(center_logo, (center_x, center_y))

    # Salva prévia em JPEG otimizado na pasta pública
    final_preview = preview.convert("RGB")
    final_preview.save(public_output_path, format="JPEG", quality=82, optimize=True)

    return {
        "preview_width": final_preview.width,
        "preview_height": final_preview.height,
        "private_path": private_output_path,
        "public_path": public_output_path,
    }