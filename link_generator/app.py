
from flask import Flask, request, render_template
import pandas as pd
import os
import re
import csv
from datetime import datetime
from urllib.parse import (
    quote_plus, urlsplit, urlunsplit, parse_qsl, urlencode
)

app = Flask(__name__)

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

GOOGLE_SHEET_CSV = (
    "https://docs.google.com/spreadsheets/d/"
    "1h5xEVRzGL5aiVG3R00w1lR86541YdikaROCskbayYS4/"
    "export?format=csv&gid=0"
)

STATS_FILE = "link_stats.csv"

DELIVERY_POC_OPTIONS = [
    "01", "02", "03", "04",
    "05", "06", "07", "08"
]

CREATIVE_SIZES = [
    "300x250",
    "320x50",
    "320x480",
    "480x320",
    "800x800"
]

TRACKING_MACROS = {
    "clickid": "{clickid}",
    "gaid": "{gaid}",
    "idfa": "{idfa}",
    "advertising_id": "{advertising_id}",
    "af_ua": "{af_ua}",
    "af_ip": "{af_ip}",
    "af_c_id": "{af_c_id}"
}

LINK_TYPES = [
    "CTA",
    "VTA",
    "CTV",
    "Onelink CTA",
    "Onelink vta"
]

STATS_COLUMNS = [
    "date",
    "campaign",
    "link_type",
    "pid_count",
    "links_generated"
]


# --------------------------------------------------
# LOAD GOOGLE SHEET DATA
# --------------------------------------------------

def load_data():

    try:

        df = pd.read_csv(
            GOOGLE_SHEET_CSV,
            dtype=str,
            keep_default_na=False,
            na_filter=False,
            encoding="utf-8-sig"
        )

        # Clean column names
        df.columns = [
            str(col).replace("\ufeff", "").strip()
            for col in df.columns
        ]

        # Clean all cell values safely
        for col in df.columns:

            df[col] = (
                df[col]
                .astype(str)
                .str.replace("\u00a0", " ", regex=False)
                .str.strip()
            )

        # Remove completely empty rows
        df = df[
            df.apply(
                lambda row: any(
                    str(value).strip() != ""
                    for value in row
                ),
                axis=1
            )
        ].reset_index(drop=True)

        # Check required columns
        required_columns = ["Campaign", "os"]

        missing_columns = [
            col for col in required_columns
            if col not in df.columns
        ]

        if missing_columns:

            raise ValueError(
                "Missing Google Sheet columns: "
                + ", ".join(missing_columns)
                + ". Please check your sheet headers."
            )

        print("Google Sheet loaded successfully.")
        print("Columns:", df.columns.tolist())
        print("Total rows:", len(df))

        return df

    except Exception as e:

        print("GOOGLE SHEET LOADING ERROR:", str(e))
        raise


# --------------------------------------------------
# TRACK LINK STATISTICS
# --------------------------------------------------

def log_link_stats(
    campaign,
    link_type,
    pid_count,
    links_generated
):

    date_str = datetime.now().strftime("%Y-%m-%d")

    rows = []

    # Read existing statistics safely
    if os.path.exists(STATS_FILE):

        try:

            with open(
                STATS_FILE,
                "r",
                newline="",
                encoding="utf-8"
            ) as f:

                reader = csv.DictReader(f)

                rows = list(reader)

        except (csv.Error, OSError):

            rows = []

    # Find matching record
    found = False

    for row in rows:

        if (
            row.get("date") == date_str
            and row.get("campaign") == campaign
            and row.get("link_type") == link_type
            and str(row.get("pid_count", "")) == str(pid_count)
        ):

            current_count = int(
                row.get("links_generated") or 0
            )

            row["links_generated"] = str(
                current_count + int(links_generated)
            )

            found = True
            break

    # Create new record
    if not found:

        rows.append({
            "date": date_str,
            "campaign": campaign,
            "link_type": link_type,
            "pid_count": str(pid_count),
            "links_generated": str(links_generated)
        })

    # Save statistics
    with open(
        STATS_FILE,
        "w",
        newline="",
        encoding="utf-8"
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=STATS_COLUMNS
        )

        writer.writeheader()

        writer.writerows(rows)


# --------------------------------------------------
# ADD OR UPDATE URL PARAMETERS
# --------------------------------------------------

def update_url_parameters(link, parameters):

    if not link:
        return link

    parts = urlsplit(link)

    query_params = parse_qsl(
        parts.query,
        keep_blank_values=True
    )

    # Parameters that must always be replaced
    override_names = {
        "af_ad",
        "af_adset"
    }

    required_names = {
        key.lower() for key in parameters
    }

    seen_names = set()
    updated_params = []

    # Process existing parameters
    for key, value in query_params:

        key_lower = key.lower()

        # Remove old af_ad and af_adset
        if key_lower in override_names:
            continue

        # Avoid duplicate tracking parameters
        if key_lower in required_names:

            if key_lower in seen_names:
                continue

            seen_names.add(key_lower)

        updated_params.append((key, value))

    # Add selected values and missing macros
    for key, value in parameters.items():

        key_lower = key.lower()

        if key_lower in override_names:

            updated_params.append((key, value))

        elif key_lower not in seen_names:

            updated_params.append((key, value))
            seen_names.add(key_lower)

    new_query = urlencode(
        updated_params,
        doseq=True,
        safe="{}"
    )

    return urlunsplit((
        parts.scheme,
        parts.netloc,
        parts.path,
        new_query,
        parts.fragment
    ))


# --------------------------------------------------
# TRACKING MACROS
# --------------------------------------------------

def apply_tracking_macros(
    link,
    campaign,
    delivery_poc,
    creative_size
):

    parameters = {}

    parameters.update(TRACKING_MACROS)

    # Creative Size -> af_ad
    if creative_size:

        parameters["af_ad"] = creative_size

    # Delivery POC -> af_adset
    if delivery_poc:

        parameters["af_adset"] = delivery_poc

    # Campaign -> c
    if campaign:

        parameters["c"] = campaign

    return update_url_parameters(
        link,
        parameters
    )


# --------------------------------------------------
# PUBLISHER MACROS
# --------------------------------------------------

def apply_publisher_macros(
    link,
    publisher,
    publisher_macros
):

    if not link or not publisher or not publisher_macros:
        return link

    macros = [
        m.strip().lstrip("&")
        for m in publisher_macros.split(",")
        if m.strip()
    ]

    for macro in macros:

        if re.search(
            rf'([?&]){re.escape(macro)}=',
            link,
            flags=re.IGNORECASE
        ):

            link = re.sub(
                rf'([?&]){re.escape(macro)}=[^&#]*',
                lambda m: (
                    m.group(1)
                    + macro
                    + "="
                    + quote_plus(publisher)
                ),
                link,
                flags=re.IGNORECASE
            )

        else:

            separator = "&" if "?" in link else "?"

            link += (
                f"{separator}{macro}="
                f"{quote_plus(publisher)}"
            )

    return link


# --------------------------------------------------
# ANGEL ONE LOGIC
# --------------------------------------------------

def apply_angel_one_logic(
    link,
    campaign,
    pid
):

    campaign_name = (
        campaign.lower()
        .replace(" ", "")
        .replace("_", "")
    )

    if campaign_name == "angelone":

        link = re.sub(
            r'(c=APP_Inno_PerformanceLaunchpad_)[^&#]*',
            lambda m: m.group(1) + pid,
            link
        )

    return link


# --------------------------------------------------
# GENERATE FINAL LINK
# --------------------------------------------------

def generate_final_link(
    base_link,
    campaign,
    pid,
    publisher,
    publisher_macros,
    delivery_poc,
    creative_size
):

    link = base_link.strip()

    # Replace existing PID
    link = re.sub(
        r'([?&])pid=[^&#]*',
        lambda m: m.group(1) + "pid=" + pid,
        link,
        flags=re.IGNORECASE
    )

    # Publisher macros
    link = apply_publisher_macros(
        link,
        publisher,
        publisher_macros
    )

    # Angel One logic
    link = apply_angel_one_logic(
        link,
        campaign,
        pid
    )

    # Tracking parameters
    link = apply_tracking_macros(
        link,
        campaign,
        delivery_poc,
        creative_size
    )

    return link


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.route("/health")
def health():

    return {
        "status": "ok",
        "message": "Link Generator is running"
    }


# --------------------------------------------------
# MAIN ROUTE
# --------------------------------------------------

@app.route("/", methods=["GET", "POST"])
def index():

    try:

        df = load_data()

    except Exception as error:

        return (
            f"Unable to load Google Sheet data: {error}",
            500
        )

    # Remove blank campaign and OS values
    campaigns = sorted([
        value for value in df["Campaign"].unique()
        if value.strip()
    ])

    oses = sorted([
        value for value in df["os"].unique()
        if value.strip()
    ])

    final_links = []

    if request.method == "POST":

        campaign = request.form.get(
            "campaign", ""
        ).strip()

        os_vals = [
            value.strip()
            for value in request.form.getlist("os")
            if value.strip()
        ]

        pid_inputs = [
            p.strip()
            for p in request.form.get("pid", "").split(",")
            if p.strip()
        ]

        publisher = request.form.get(
            "publisher", ""
        ).strip()

        delivery_poc = request.form.get(
            "delivery_poc", ""
        ).strip()

        creative_size = request.form.get(
            "creative_size", ""
        ).strip()

        selected_link_types = request.form.getlist(
            "link_type"
        )

        # ------------------------------------------
        # VALIDATION
        # ------------------------------------------

        if creative_size not in CREATIVE_SIZES:

            final_links.append(
                "Please select a valid Creative Size."
            )

        elif delivery_poc not in DELIVERY_POC_OPTIONS:

            final_links.append(
                "Please select a valid Delivery POC."
            )

        elif not campaign:

            final_links.append(
                "Please select a Campaign."
            )

        elif not os_vals:

            final_links.append(
                "Please select at least one OS."
            )

        elif not pid_inputs:

            final_links.append(
                "Please enter at least one PID."
            )

        elif not selected_link_types:

            final_links.append(
                "Please select at least one Link Type."
            )

        else:

            row_matches = df[
                (df["Campaign"] == campaign)
                & (df["os"].isin(os_vals))
            ]

            if row_matches.empty:

                final_links.append(
                    "No matching campaign and OS found."
                )

            else:

                generated_set = set()

                # ----------------------------------
                # SPECIAL LINKS
                # ----------------------------------

                for lt in [
                    "Onelink CTA",
                    "Onelink vta",
                    "CTV"
                ]:

                    if lt not in selected_link_types:
                        continue

                    base_link = ""
                    row_ref = None

                    for _, row in row_matches.iterrows():

                        value = str(
                            row.get(lt, "")
                        ).strip()

                        if value:

                            base_link = value
                            row_ref = row
                            break

                    if not base_link:
                        continue

                    publisher_macros = str(
                        row_ref.get(
                            "Publisher name", ""
                        )
                    ).strip()

                    for pid in pid_inputs:

                        key = (lt, pid)

                        if key in generated_set:
                            continue

                        link = generate_final_link(
                            base_link,
                            campaign,
                            pid,
                            publisher,
                            publisher_macros,
                            delivery_poc,
                            creative_size
                        )

                        final_links.append(
                            f"{lt} (PID: {pid}): {link}"
                        )

                        generated_set.add(key)

                    log_link_stats(
                        campaign,
                        lt,
                        len(pid_inputs),
                        len(pid_inputs)
                    )

                # ----------------------------------
                # NORMAL LINKS
                # ----------------------------------

                for _, row in row_matches.iterrows():

                    os_val = str(
                        row.get("os", "")
                    ).strip()

                    publisher_macros = str(
                        row.get("Publisher name", "")
                    ).strip()

                    for lt in selected_link_types:

                        if lt in [
                            "Onelink CTA",
                            "Onelink vta",
                            "CTV"
                        ]:
                            continue

                        base_link = str(
                            row.get(lt, "")
                        ).strip()

                        if not base_link:
                            continue

                        generated_count = 0

                        for pid in pid_inputs:

                            key = (
                                lt,
                                os_val,
                                pid
                            )

                            if key in generated_set:
                                continue

                            link = generate_final_link(
                                base_link,
                                campaign,
                                pid,
                                publisher,
                                publisher_macros,
                                delivery_poc,
                                creative_size
                            )

                            final_links.append(
                                f"{lt} (OS: {os_val}, "
                                f"PID: {pid}): {link}"
                            )

                            generated_set.add(key)

                            generated_count += 1

                        if generated_count:

                            log_link_stats(
                                campaign,
                                lt,
                                len(pid_inputs),
                                generated_count
                            )

    return render_template(
        "index.html",
        campaigns=campaigns,
        oses=oses,
        link_types=LINK_TYPES,
        delivery_poc_options=DELIVERY_POC_OPTIONS,
        creative_sizes=CREATIVE_SIZES,
        final_links=final_links
    )


# --------------------------------------------------
# RUN APPLICATION
# --------------------------------------------------

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
