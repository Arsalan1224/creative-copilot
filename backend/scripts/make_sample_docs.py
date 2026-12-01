"""Makes the sample documents in sample_data/. The brand and its rules are made up.

Run from the project folder: make sample-docs
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

from fpdf import FPDF

# The guide says nothing about discounts on purpose: the assistant must notice that.
BRAND_GUIDE = [
    [
        ("1. About this guide", []),
        (
            "",
            [
                "Marigold & Thread makes bedding, towels and blankets for everyday homes. This "
                "guide keeps our advertising recognisable and honest. It applies to every paid "
                "ad, on every channel, whether we make it or an agency does.",
                "Rules are numbered so that reviewers can point to them. A hook is the first "
                "line a viewer hears or reads.",
            ],
        ),
        ("2. Voice and tone", []),
        (
            "",
            [
                "V1. Sound like a calm, observant friend. We notice small things about home life.",
                'V2. Prefer concrete details over adjectives. "We washed this towel fifty '
                'times" is better than "amazing quality".',
                "V3. Be warm without being cute. Never talk down to the viewer or make them "
                "feel foolish.",
                "V4. Write in plain English. Urdu words are welcome where they are natural.",
            ],
        ),
    ],
    [
        ("3. Hook rules", []),
        (
            "",
            [
                "H1. Write hooks in sentence case. Never use words in all capitals for emphasis.",
                "H2. Keep hooks under 12 words.",
                "H3. Open with a situation, a question or a small story, not with a command "
                'such as "Stop scrolling".',
                "H4. Use at most one emoji, and never at the start of a hook.",
                "H5. Use at most one exclamation mark. Most hooks need none.",
                "H6. Do not shame the viewer or say they are doing something wrong.",
            ],
        ),
        ("4. Claims", []),
        (
            "",
            [
                'C1. Do not use superlatives we cannot prove, such as "cheapest", "best" or '
                '"warmest on earth".',
                "C2. Make no medical or health claims. Our products do not treat, cure or "
                "prevent anything.",
                'C3. Phrases such as "scientifically proven" or "doctors say" need a '
                "published source, approved by the legal team.",
                'C4. Do not use the words "guaranteed" or "100%" about results.',
                "C5. Never criticise or compare with other brands, named or unnamed.",
            ],
        ),
    ],
    [
        ("5. Calls to action", []),
        (
            "",
            [
                'A1. Recommended wording: "Shop now", "Explore", "See how", "Learn more" '
                'and "Find yours".',
                'A2. For members, use "Join the club".',
                'A3. Avoid pressure wording such as "Buy now", "Hurry" or "Grab it".',
                'A4. Never use "Click here". Say what happens next instead.',
            ],
        ),
        ("6. Visual style", []),
        (
            "",
            [
                "S1. Use natural light and real rooms. Avoid empty studio backgrounds.",
                "S2. Show the product in use within the first three seconds of a video.",
                "S3. Primary colours are marigold (#E8A317) and ink (#22252B). Use cream for "
                "backgrounds.",
                "S4. Place the logo at the end of a video, or bottom right on an image.",
                "S5. Add captions to every video.",
            ],
        ),
    ],
    [
        ("7. Approval", []),
        (
            "",
            [
                "P1. Every ad is checked against this guide before launch. The reviewer records "
                "the numbers of any rules it breaks.",
                "P2. An ad that breaks a Claims rule may not run, even for a test.",
                "P3. Other exceptions need written approval from the brand lead.",
            ],
        ),
    ],
]

CAMPAIGN_BRIEF = """\
CAMPAIGN BRIEF
Campaign: Winter Launch 2026
Client: Marigold & Thread (a made-up brand)
Prepared by: Brand team

OBJECTIVE
Introduce the new winter blankets and quilts, and make Marigold & Thread the first name people
think of when the weather turns.

AUDIENCE
Households in Lahore, Islamabad and Peshawar, aged 25 to 45, who buy bedding once or twice a year
and usually wait until it is already cold.

KEY MESSAGE
Be ready before the first cold night.
Remind people of the discomfort of being caught unprepared, then show how simple it is to be ready.

SUPPORTING POINTS
- Each quilt takes 14 hours to stitch.
- Three weights, for three kinds of room.
- Made from cotton that can be washed at home.

TONE
Calm and a little nostalgic. Family memories work well. No fear and no pressure.

CHANNELS AND FORMATS
Short videos of 15 to 40 seconds, and single images. Video carries the story; images explain the
choice of weight.

SUCCESS MEASURES
- Return on ad spend (ROAS) of at least 3 across the campaign.
- Cost per purchase below PKR 1,200.

TIMELINE
Ads launch from September. The range opens in stores on the first Friday of the season.
"""


def make_brand_guide(path: Path) -> None:
    pdf = FPDF(format="A4")
    # A fixed date keeps the file identical on every run.
    pdf.set_creation_date(datetime(2026, 12, 1, tzinfo=UTC))
    pdf.set_title("Marigold & Thread brand guide")
    pdf.set_margin(22)
    for number, page in enumerate(BRAND_GUIDE):
        pdf.add_page()
        if number == 0:
            pdf.set_font("Helvetica", "B", 20)
            pdf.cell(text="Marigold & Thread brand guide", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(6)
        for heading, paragraphs in page:
            if heading:
                pdf.set_font("Helvetica", "B", 14)
                pdf.cell(text=heading, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)
            pdf.set_font("Helvetica", size=11)
            for paragraph in paragraphs:
                pdf.multi_cell(w=0, h=6, text=paragraph, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)
    pdf.output(str(path))


def main(folder: Path) -> None:
    make_brand_guide(folder / "brand_guide.pdf")
    brief = folder / "campaign_brief.txt"
    brief.write_text(CAMPAIGN_BRIEF, encoding="utf-8", newline="\n")
    print(f"Wrote brand_guide.pdf and campaign_brief.txt to {folder}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "/sample_data"))
