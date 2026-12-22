"""Build consistent, 3D-shaded SellGym Mascot ("Coach Rep") poses and Gym Equipment Stickers.

All assets share locked brand palette tokens (#062056 Deep Navy, #0B2F70 Slate Navy,
#84F500 Electric Lime), three-point studio lighting gradients, and consistent
character anatomy across every pose. Outputs both editable SVG masters
(marketing/brand-assets/masters/) and web-ready transparent exports
(marketing/public/assets/brand/).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MASTERS = ROOT / "brand-assets" / "masters"
PUBLIC_MASCOT = ROOT / "public" / "assets" / "brand" / "mascot"
PUBLIC_STICKERS = ROOT / "public" / "assets" / "brand" / "stickers"

for d in (MASTERS / "mascot", MASTERS / "stickers", PUBLIC_MASCOT, PUBLIC_STICKERS):
    d.mkdir(parents=True, exist_ok=True)


SHARED_DEFS = """  <defs>
    <!-- Studio 3D Skin & Shading -->
    <linearGradient id="sgSkin" x1="0.2" y1="0" x2="0.8" y2="1">
      <stop offset="0%" stop-color="#FFD8BA"/>
      <stop offset="55%" stop-color="#F2B58D"/>
      <stop offset="100%" stop-color="#D48458"/>
    </linearGradient>
    <linearGradient id="sgSkinShadow" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#E59C72"/>
      <stop offset="100%" stop-color="#B96A42"/>
    </linearGradient>

    <!-- Brand Hair & Navy Jersey -->
    <linearGradient id="sgHair" x1="0.1" y1="0" x2="0.9" y2="1">
      <stop offset="0%" stop-color="#1E3A7A"/>
      <stop offset="50%" stop-color="#0B2356"/>
      <stop offset="100%" stop-color="#04102E"/>
    </linearGradient>
    <linearGradient id="sgNavyShirt" x1="0.15" y1="0" x2="0.85" y2="1">
      <stop offset="0%" stop-color="#194294"/>
      <stop offset="48%" stop-color="#062056"/>
      <stop offset="100%" stop-color="#031130"/>
    </linearGradient>
    <linearGradient id="sgJoggers" x1="0.2" y1="0" x2="0.8" y2="1">
      <stop offset="0%" stop-color="#1E366D"/>
      <stop offset="55%" stop-color="#0B2354"/>
      <stop offset="100%" stop-color="#051332"/>
    </linearGradient>

    <!-- Electric Lime Glow & Metallic -->
    <linearGradient id="sgLime" x1="0.1" y1="0" x2="0.9" y2="1">
      <stop offset="0%" stop-color="#B6FF4D"/>
      <stop offset="50%" stop-color="#84F500"/>
      <stop offset="100%" stop-color="#5BB300"/>
    </linearGradient>
    <linearGradient id="sgMetal" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#F8FAFC"/>
      <stop offset="45%" stop-color="#CBD5E1"/>
      <stop offset="100%" stop-color="#64748B"/>
    </linearGradient>
    <linearGradient id="sgPlateDark" x1="0.1" y1="0" x2="0.9" y2="1">
      <stop offset="0%" stop-color="#334155"/>
      <stop offset="50%" stop-color="#1E293B"/>
      <stop offset="100%" stop-color="#090F1E"/>
    </linearGradient>
    <radialGradient id="sgGroundShadow" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#062056" stop-opacity="0.24"/>
      <stop offset="65%" stop-color="#062056" stop-opacity="0.09"/>
      <stop offset="100%" stop-color="#062056" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="sgAura" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#84F500" stop-opacity="0.24"/>
      <stop offset="70%" stop-color="#0B2F70" stop-opacity="0.06"/>
      <stop offset="100%" stop-color="#84F500" stop-opacity="0"/>
    </radialGradient>
    <filter id="sgSoftDrop" x="-20%" y="-20%" width="140%" height="140%">
      <feDropShadow dx="0" dy="8" stdDeviation="8" flood-color="#062056" flood-opacity="0.18"/>
    </filter>
  </defs>"""


def coach_rep_head(expression: str = "confident") -> str:
    """Locked head, hair, eyes, brows, and expression for Coach Rep."""
    if expression == "thinking":
        mouth = '<path d="M148 111 Q158 110 165 112" stroke="#7C3F28" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
        brows = (
            '<path d="M137 82 Q145 78 152 81" stroke="#06183D" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
            '<path d="M162 84 Q170 81 177 83" stroke="#06183D" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
        )
    elif expression == "celebrate":
        mouth = (
            '<path d="M145 107 Q157 120 170 107 Z" fill="#FFFFFF" stroke="#7C3F28" stroke-width="2.2" stroke-linejoin="round"/>'
        )
        brows = (
            '<path d="M137 80 Q145 75 152 79" stroke="#06183D" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
            '<path d="M162 79 Q170 75 178 80" stroke="#06183D" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
        )
    else:
        mouth = (
            '<path d="M146 108 Q157 117 169 107" stroke="#FFFFFF" stroke-width="4.2" stroke-linecap="round" fill="none"/>'
            '<path d="M145 108 Q157 118 170 107" stroke="#7C3F28" stroke-width="2.2" stroke-linecap="round" fill="none"/>'
        )
        brows = (
            '<path d="M137 81 Q145 77 152 81" stroke="#06183D" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
            '<path d="M162 81 Q170 77 178 81" stroke="#06183D" stroke-width="3.2" stroke-linecap="round" fill="none"/>'
        )

    return f"""  <!-- Neck & Head -->
  <path d="M143 116 L143 136 Q157 143 171 136 L171 116 Z" fill="url(#sgSkinShadow)"/>
  <!-- Ears -->
  <ellipse cx="127" cy="95" rx="6.5" ry="9.5" fill="url(#sgSkinShadow)"/>
  <ellipse cx="187" cy="95" rx="6.5" ry="9.5" fill="url(#sgSkinShadow)"/>
  <!-- Sculpted Face -->
  <path d="M129 82 C129 56 185 56 185 82 L185 98 C185 117 171 126 157 126 C143 126 129 117 129 98 Z" fill="url(#sgSkin)"/>
  <!-- Soft facial specular -->
  <ellipse cx="145" cy="99" rx="7" ry="4" fill="#FF9E7A" opacity="0.24"/>
  <ellipse cx="169" cy="99" rx="7" ry="4" fill="#FF9E7A" opacity="0.24"/>
  <!-- Hair (swept athletic volume) -->
  <path d="M127 83 C124 62 138 45 161 45 C180 45 190 58 187 82 C182 70 173 66 157 67 C144 68 134 73 127 83 Z" fill="url(#sgHair)"/>
  <path d="M141 53 Q158 47 174 55" stroke="#4D77CF" stroke-width="3.5" stroke-linecap="round" opacity="0.45" fill="none"/>
  <!-- Expressive Eyes -->
  <ellipse cx="145" cy="92" rx="4.4" ry="5.2" fill="#06183D"/>
  <ellipse cx="169" cy="92" rx="4.4" ry="5.2" fill="#06183D"/>
  <circle cx="146.5" cy="90.3" r="1.6" fill="#FFFFFF"/>
  <circle cx="170.5" cy="90.3" r="1.6" fill="#FFFFFF"/>
  <!-- Nose -->
  <path d="M156 91 L154 100 Q157 102 160 100" stroke="#B96A42" stroke-width="2.2" stroke-linecap="round" fill="none"/>
  {brows}
  {mouth}"""


COACH_LEGS_AND_TORSO = """  <!-- Ground shadow -->
  <ellipse cx="157" cy="366" rx="74" ry="13" fill="url(#sgGroundShadow)"/>
  <!-- Athletic Sneakers & Legs -->
  <path d="M132 238 L124 342 L145 342 L153 256 Z" fill="url(#sgJoggers)"/>
  <path d="M161 256 L169 342 L190 342 L182 238 Z" fill="url(#sgJoggers)"/>
  <!-- Lime athletic stripe on joggers -->
  <path d="M128 250 L125 332" stroke="#84F500" stroke-width="3" stroke-linecap="round" opacity="0.85"/>
  <path d="M186 250 L189 332" stroke="#84F500" stroke-width="3" stroke-linecap="round" opacity="0.85"/>
  <!-- Shoes -->
  <path d="M114 352 C114 342 126 338 146 338 L149 354 C135 357 120 357 114 352 Z" fill="#062056"/>
  <path d="M114 352 Q132 356 149 353 L149 358 Q132 361 114 357 Z" fill="url(#sgLime)"/>
  <path d="M165 338 C185 338 199 342 199 352 C193 357 178 357 165 354 Z" fill="#062056"/>
  <path d="M165 353 Q182 356 199 352 L199 357 Q182 361 165 358 Z" fill="url(#sgLime)"/>
  <!-- Athletic V-taper Torso in SellGym Navy Jersey -->
  <path d="M111 142 C125 130 189 130 203 142 L191 242 C173 248 141 248 123 242 Z" fill="url(#sgNavyShirt)" filter="url(#sgSoftDrop)"/>
  <!-- Collar trim -->
  <path d="M138 134 Q157 146 176 134" stroke="#84F500" stroke-width="3.5" stroke-linecap="round" fill="none"/>
  <!-- Chest Emblem (Stylized SellGym node 'S') -->
  <circle cx="157" cy="181" r="17" fill="#0B2F70" stroke="#84F500" stroke-width="2.5" opacity="0.95"/>
  <path d="M163 173 H153 C149 173 148 178 153 179 L161 181 C166 182 165 188 160 188 H150" stroke="#84F500" stroke-width="3.5" stroke-linecap="round" fill="none"/>"""


def build_dumbbell(cx: int, cy: int, angle: int = 0) -> str:
    return f"""  <g transform="translate({cx},{cy}) rotate({angle})">
    <rect x="-26" y="-5" width="52" height="10" rx="4" fill="url(#sgMetal)"/>
    <rect x="-34" y="-17" width="12" height="34" rx="4" fill="url(#sgPlateDark)"/>
    <rect x="-24" y="-14" width="6" height="28" rx="2.5" fill="url(#sgLime)"/>
    <rect x="22" y="-17" width="12" height="34" rx="4" fill="url(#sgPlateDark)"/>
    <rect x="18" y="-14" width="6" height="28" rx="2.5" fill="url(#sgLime)"/>
  </g>"""


def build_mail_plane(cx: int, cy: int, scale: float = 1.0) -> str:
    return f"""  <g transform="translate({cx},{cy}) scale({scale})" filter="url(#sgSoftDrop)">
    <rect x="-28" y="-20" width="56" height="40" rx="10" fill="#FFFFFF" stroke="#062056" stroke-width="3.2"/>
    <path d="M-24 -15 L0 4 L24 -15" fill="none" stroke="#0B2F70" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="22" cy="-16" r="10" fill="url(#sgLime)" stroke="#062056" stroke-width="2.5"/>
    <path d="M18 -16 L21 -13 L26 -19" fill="none" stroke="#062056" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
  </g>"""


POSES = {
    "mascot-hero": {
        "exp": "confident",
        "arms": f"""
  <!-- Right Arm Curling Dumbbell -->
  <g class="sg-curl-arm">
    <path d="M113 145 C92 152 76 174 82 195 C87 209 98 206 98 192" stroke="url(#sgSkin)" stroke-width="24" stroke-linecap="round" fill="none"/>
    <path d="M84 195 C78 175 74 158 76 146" stroke="url(#sgSkin)" stroke-width="20" stroke-linecap="round" fill="none"/>
    <rect x="65" y="156" width="22" height="9" rx="4" fill="url(#sgLime)"/>
    <circle cx="75" cy="140" r="11" fill="url(#sgSkin)"/>
    {build_dumbbell(75, 134, -14)}
  </g>
  <!-- Left Arm Presenting Outbound Envelope -->
  <g class="sg-float-prop">
    <path d="M201 145 C224 156 238 176 248 164" stroke="url(#sgSkin)" stroke-width="23" stroke-linecap="round" fill="none"/>
    <rect x="234" y="156" width="18" height="10" rx="4" transform="rotate(-24 243 161)" fill="url(#sgLime)"/>
    <circle cx="252" cy="158" r="11" fill="url(#sgSkin)"/>
    {build_mail_plane(262, 114, 1.05)}
  </g>""",
    },
    "mascot-welcome": {
        "exp": "confident",
        "arms": f"""
  <!-- Right Arm Friendly Wave -->
  <g class="sg-wave-arm">
    <path d="M113 146 C86 140 66 116 68 88" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
    <rect x="57" y="102" width="20" height="8" rx="4" transform="rotate(-12 67 106)" fill="url(#sgLime)"/>
    <circle cx="68" cy="80" r="12" fill="url(#sgSkin)"/>
  </g>
  <!-- Left Arm Holding Dumbbell at Side -->
  <path d="M201 146 C220 165 224 205 216 232" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
  <circle cx="215" cy="238" r="11" fill="url(#sgSkin)"/>
  {build_dumbbell(215, 244, 6)}""",
    },
    "mascot-training": {
        "exp": "confident",
        "arms": f"""
  <!-- Both Arms Overhead Press Discipline -->
  <g class="sg-curl-arm">
    <path d="M113 145 C86 135 76 105 84 74" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
    <path d="M201 145 C228 135 238 105 230 74" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
    <circle cx="84" cy="68" r="11" fill="url(#sgSkin)"/>
    <circle cx="230" cy="68" r="11" fill="url(#sgSkin)"/>
    {build_dumbbell(84, 58, 0)}
    {build_dumbbell(230, 58, 0)}
  </g>""",
    },
    "mascot-success": {
        "exp": "celebrate",
        "arms": f"""
  <!-- Raised Victory Fist & Sparkles -->
  <path d="M113 146 C86 132 72 100 76 68" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
  <circle cx="76" cy="62" r="12" fill="url(#sgSkin)"/>
  <path d="M201 146 C224 166 226 196 218 212" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
  <circle cx="217" cy="218" r="11" fill="url(#sgSkin)"/>
  <g class="sg-float-prop">
    {build_mail_plane(254, 128, 1.0)}
    <path d="M50 42 L54 52 L64 56 L54 60 L50 70 L46 60 L36 56 L46 52 Z" fill="url(#sgLime)"/>
    <circle cx="250" cy="74" r="6" fill="#84F500"/>
  </g>""",
    },
    "mascot-progress": {
        "exp": "confident",
        "arms": f"""
  <!-- Growth Bar Chart Prop on Right -->
  <g transform="translate(216,120)" filter="url(#sgSoftDrop)">
    <rect x="0" y="96" width="18" height="38" rx="5" fill="#1E3A7A"/>
    <rect x="24" y="68" width="18" height="66" rx="5" fill="#0B2F70"/>
    <rect x="48" y="34" width="18" height="100" rx="5" fill="url(#sgLime)"/>
    <path d="M4 76 L28 46 L56 14" stroke="#84F500" stroke-width="5" stroke-linecap="round" fill="none"/>
    <path d="M46 14 L58 12 L56 24" stroke="#84F500" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
  </g>
  <path d="M113 146 C92 168 92 204 104 226" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
  <circle cx="106" cy="232" r="11" fill="url(#sgSkin)"/>
  {build_dumbbell(106, 238, 10)}
  <path d="M201 146 C220 154 234 152 246 140" stroke="url(#sgSkin)" stroke-width="21" stroke-linecap="round" fill="none"/>
  <circle cx="250" cy="136" r="10.5" fill="url(#sgSkin)"/>""",
    },
    "mascot-thinking": {
        "exp": "thinking",
        "arms": f"""
  <!-- Right Hand on Chin, Left Arm Crossed -->
  <path d="M113 146 C88 170 96 196 130 194 L188 190" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
  <path d="M201 146 C220 162 212 184 188 168 C172 156 164 132 162 124" stroke="url(#sgSkin)" stroke-width="20" stroke-linecap="round" fill="none"/>
  <circle cx="162" cy="121" r="9.5" fill="url(#sgSkin)"/>
  <!-- Floating Idea Gear + Mail Spark -->
  <g class="sg-float-prop">
    <circle cx="242" cy="78" r="24" fill="#FFFFFF" stroke="#062056" stroke-width="3" filter="url(#sgSoftDrop)"/>
    <path d="M230 78 L238 86 L254 70" stroke="#84F500" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
  </g>""",
    },
    "mascot-pointing": {
        "exp": "confident",
        "arms": f"""
  <!-- Right Arm on Hip, Left Arm Pointing toward CTA/Card -->
  <path d="M113 146 C86 168 88 202 120 212" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
  <circle cx="122" cy="212" r="10" fill="url(#sgSkin)"/>
  <path d="M201 145 C232 146 258 140 282 132" stroke="url(#sgSkin)" stroke-width="22" stroke-linecap="round" fill="none"/>
  <rect x="252" y="130" width="16" height="9" rx="4" transform="rotate(-18 260 135)" fill="url(#sgLime)"/>
  <circle cx="286" cy="130" r="11" fill="url(#sgSkin)"/>
  <path d="M294 128 L308 123" stroke="url(#sgSkin)" stroke-width="7.5" stroke-linecap="round"/>""",
    },
}


STICKERS = {
    "sticker-dumbbell-mail": f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" fill="none">
  {SHARED_DEFS}
  <ellipse cx="90" cy="152" rx="56" ry="11" fill="url(#sgGroundShadow)"/>
  <g transform="translate(90,94) rotate(-14)" filter="url(#sgSoftDrop)">
    <rect x="-46" y="-8" width="92" height="16" rx="6" fill="url(#sgMetal)"/>
    <rect x="-64" y="-30" width="22" height="60" rx="8" fill="url(#sgPlateDark)"/>
    <rect x="-44" y="-24" width="10" height="48" rx="4" fill="url(#sgLime)"/>
    <rect x="42" y="-30" width="22" height="60" rx="8" fill="url(#sgPlateDark)"/>
    <rect x="34" y="-24" width="10" height="48" rx="4" fill="url(#sgLime)"/>
  </g>
  {build_mail_plane(128, 52, 0.85)}
</svg>""",
    "sticker-weight-plate": f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" fill="none">
  {SHARED_DEFS}
  <ellipse cx="90" cy="156" rx="52" ry="10" fill="url(#sgGroundShadow)"/>
  <g filter="url(#sgSoftDrop)">
    <circle cx="90" cy="88" r="62" fill="url(#sgNavyShirt)" stroke="#04102E" stroke-width="4"/>
    <circle cx="90" cy="88" r="50" fill="none" stroke="url(#sgLime)" stroke-width="7" stroke-dasharray="235 80" stroke-linecap="round"/>
    <circle cx="90" cy="88" r="24" fill="url(#sgPlateDark)" stroke="#64748B" stroke-width="3"/>
    <circle cx="90" cy="88" r="10" fill="#F8FAFC"/>
    <rect x="85" y="34" width="10" height="14" rx="4" fill="#84F500"/>
    <rect x="85" y="128" width="10" height="14" rx="4" fill="#84F500"/>
  </g>
</svg>""",
    "sticker-stopwatch": f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" fill="none">
  {SHARED_DEFS}
  <ellipse cx="90" cy="158" rx="48" ry="9" fill="url(#sgGroundShadow)"/>
  <g filter="url(#sgSoftDrop)">
    <rect x="76" y="18" width="28" height="12" rx="5" fill="url(#sgNavyShirt)"/>
    <rect x="84" y="28" width="12" height="12" fill="url(#sgMetal)"/>
    <path d="M132 42 L144 32" stroke="#062056" stroke-width="9" stroke-linecap="round"/>
    <circle cx="90" cy="94" r="58" fill="url(#sgNavyShirt)" stroke="#04102E" stroke-width="4"/>
    <circle cx="90" cy="94" r="46" fill="#FFFFFF"/>
    <path d="M90 54 A40 40 0 0 1 128 84" fill="none" stroke="url(#sgLime)" stroke-width="8" stroke-linecap="round"/>
    <circle cx="90" cy="94" r="6" fill="#062056"/>
    <path d="M90 94 L112 72" stroke="#062056" stroke-width="5" stroke-linecap="round"/>
    <path d="M90 94 L90 62" stroke="#84F500" stroke-width="4" stroke-linecap="round"/>
  </g>
</svg>""",
    "sticker-kettlebell": f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" fill="none">
  {SHARED_DEFS}
  <ellipse cx="90" cy="156" rx="48" ry="9" fill="url(#sgGroundShadow)"/>
  <g filter="url(#sgSoftDrop)">
    <path d="M58 72 C58 34 122 34 122 72" stroke="url(#sgMetal)" stroke-width="15" stroke-linecap="round" fill="none"/>
    <path d="M40 106 C40 70 62 58 90 58 C118 58 140 70 140 106 C140 138 118 150 90 150 C62 150 40 138 40 106 Z" fill="url(#sgNavyShirt)"/>
    <circle cx="90" cy="106" r="24" fill="#0B2F70" stroke="#84F500" stroke-width="4"/>
    <path d="M80 106 L87 113 L102 98" stroke="#84F500" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
  </g>
</svg>""",
    "sticker-barbell-growth": f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" fill="none">
  {SHARED_DEFS}
  <ellipse cx="90" cy="152" rx="58" ry="9" fill="url(#sgGroundShadow)"/>
  <g filter="url(#sgSoftDrop)">
    <rect x="20" y="96" width="140" height="12" rx="6" fill="url(#sgMetal)"/>
    <rect x="24" y="64" width="16" height="76" rx="6" fill="url(#sgNavyShirt)"/>
    <rect x="42" y="74" width="12" height="56" rx="5" fill="url(#sgLime)"/>
    <rect x="140" y="64" width="16" height="76" rx="6" fill="url(#sgNavyShirt)"/>
    <rect x="126" y="74" width="12" height="56" rx="5" fill="url(#sgLime)"/>
    <path d="M68 78 L86 58 L102 68 L124 38" stroke="#84F500" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M110 38 L126 36 L124 52" stroke="#84F500" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>
  </g>
</svg>""",
    "sticker-gym-bag": f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" fill="none">
  {SHARED_DEFS}
  <ellipse cx="90" cy="154" rx="56" ry="10" fill="url(#sgGroundShadow)"/>
  <g filter="url(#sgSoftDrop)">
    <path d="M64 62 C64 38 116 38 116 62" stroke="#0B2F70" stroke-width="9" stroke-linecap="round" fill="none"/>
    <rect x="28" y="62" width="124" height="76" rx="26" fill="url(#sgNavyShirt)"/>
    <rect x="64" y="62" width="10" height="76" fill="url(#sgLime)"/>
    <rect x="106" y="62" width="10" height="76" fill="url(#sgLime)"/>
    <rect x="74" y="88" width="32" height="24" rx="6" fill="#FFFFFF"/>
    <path d="M77 92 L90 102 L103 92" stroke="#062056" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
  </g>
</svg>""",
}


def build_mascot_svg(name: str, cfg: dict) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 385" fill="none" role="img" aria-label="SellGym Coach Rep {name.replace('mascot-', '').replace('-', ' ')}">
{SHARED_DEFS}
  <ellipse cx="157" cy="210" rx="126" ry="126" fill="url(#sgAura)"/>
{COACH_LEGS_AND_TORSO}
{cfg['arms']}
{coach_rep_head(cfg['exp'])}
</svg>"""


def main():
    for name, cfg in POSES.items():
        svg = build_mascot_svg(name, cfg)
        (MASTERS / "mascot" / f"{name}.svg").write_text(svg, encoding="utf-8")
        (PUBLIC_MASCOT / f"{name}.svg").write_text(svg, encoding="utf-8")
        print(f"Wrote mascot {name}.svg ({len(svg)} bytes)")

    for name, svg in STICKERS.items():
        (MASTERS / "stickers" / f"{name}.svg").write_text(svg, encoding="utf-8")
        (PUBLIC_STICKERS / f"{name}.svg").write_text(svg, encoding="utf-8")
        print(f"Wrote sticker {name}.svg ({len(svg)} bytes)")


if __name__ == "__main__":
    main()
