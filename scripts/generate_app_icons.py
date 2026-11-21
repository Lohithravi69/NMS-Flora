"""
Generates production app icons for NMS Flora across Windows, Linux, and Android.
Creates 192x192, 512x512, and ICO icons with transparent/gradient floral branding.
"""

import os
from PIL import Image, ImageDraw, ImageFont

def generate_icons():
    output_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src/web/static/img'))
    os.makedirs(output_dir, exist_ok=True)
    
    sizes = [192, 512]
    
    for size in sizes:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        
        # Background rounded badge / circle with modern cyan-emerald gradient simulation
        padding = int(size * 0.04)
        r = size - 2 * padding
        
        # Outer soft glow / shadow
        draw.ellipse([padding - 2, padding - 2, size - padding + 2, size - padding + 2], fill=(2, 132, 199, 120))
        # Main primary circle
        draw.ellipse([padding, padding, size - padding, size - padding], fill=(15, 23, 42, 255))
        
        # Inner floral accent ring
        ring_pad = int(size * 0.10)
        draw.ellipse([ring_pad, ring_pad, size - ring_pad, size - ring_pad], outline=(16, 185, 129, 230), width=max(2, int(size * 0.02)))
        
        # Flower petals pattern in center
        cx, cy = size // 2, size // 2
        petal_rad = int(size * 0.22)
        import math
        
        # 8 golden-ratio flower petals
        num_petals = 8
        for i in range(num_petals):
            angle = i * (2 * math.pi / num_petals)
            px = cx + int(petal_rad * 0.65 * math.cos(angle))
            py = cy + int(petal_rad * 0.65 * math.sin(angle))
            pr = int(petal_rad * 0.45)
            # Emerald & Sky blue alternating petals
            color = (2, 132, 199, 210) if i % 2 == 0 else (16, 185, 129, 220)
            draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=color)
            
        # Flower center core
        center_r = int(petal_rad * 0.42)
        draw.ellipse([cx - center_r, cy - center_r, cx + center_r, cy + center_r], fill=(245, 158, 11, 255))
        inner_core_r = int(center_r * 0.5)
        draw.ellipse([cx - inner_core_r, cy - inner_core_r, cx + inner_core_r, cy + inner_core_r], fill=(255, 255, 255, 240))
        
        # Text "NMS" at bottom
        # Let's save icon
        out_path = os.path.join(output_dir, f"icon-{size}.png")
        img.save(out_path, "PNG")
        print(f"Generated: {out_path}")
        
    # Also save standard icon.png (512x512)
    img_512 = Image.open(os.path.join(output_dir, "icon-512.png"))
    icon_png_path = os.path.join(output_dir, "icon.png")
    img_512.save(icon_png_path, "PNG")
    
    # Save Windows favicon.ico
    favicon_path = os.path.abspath(os.path.join(output_dir, "../favicon.ico"))
    img_ico = Image.open(os.path.join(output_dir, "icon-192.png"))
    img_ico.save(favicon_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128)])
    print(f"Generated: {favicon_path}")

if __name__ == '__main__':
    generate_icons()
