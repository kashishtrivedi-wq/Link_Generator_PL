
from flask import Flask, request, render_template
import pandas as pd
import os
import re
from datetime import datetime
from urllib.parse import (
    quote_plus, urlsplit, urlunsplit, parse_qsl, urlencode
)

app = Flask(__name__)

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

# Required tracking parameters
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


# --------------------------------------------------
# CREATE STATISTICS FILE
# --------------------------------------------------

if not os.path.exists(STATS_FILE):
    with open(STATS_FILE, "w", encoding="utf-8") as f:
        f.write(
            "date,campaign,link_type,pid_count,links_generated\n"
        )


# --------------------------------------------------
# LOAD GOOGLE SHEET DATA
# --------------------------------------------------

def load_data():

    df = pd.read_csv(GOOGLE_SHEET_CSV)

    df.columns = df.columns.str.strip()

    df = df.apply(
        lambda col: col.map(
            lambda value: (
                value.strip().replace("\u00A0", " ")
                if isinstance(value, str)
                else value
            )
        )
    )

    df.fillna("", inplace=True)

    return df


# --------------------------------------------------
# TRACK LINK STATISTICS
# --------------------------------------------------

def log_link_stats(campaign, link_type, pid_count, links_generated):

    date_str = datetime.now().strftime("%Y-%m-%d")

    if os.path.exists(STATS_FILE):
        stats_df = pd.read_csv(STATS_FILE)
    else:
        stats_df = pd.DataFrame(columns=[
            "date",
            "campaign",
            "link_type",
            "pid_count",
            "links_generated"
        ])

    mask = (
        (stats_df["date"] == date_str) &
        (stats_df["campaign"] == campaign) &
        (stats_df["link_type"] == link_type) &
        (stats_df["pid_count"] == pid_count)
    )

    if mask.any():

        stats_df.loc[mask, "links_generated"] += links_generated

    else:

        stats_df = pd.concat([
            stats_df,
            pd.DataFrame([{
                "date": date_str,
                "campaign": campaign,
                "link_type": link_type,
                "pid_count": pid_count,
                "links_generated": links_generated
            }])
        ], ignore_index=True)

    stats_df.to_csv(STATS_FILE, index=False)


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

    # All parameter names supplied by this function
    required_names = {
        key.lower() for key in parameters
    }

    seen_names = set()
    updated_params = []

    # Process existing URL parameters
    for key, value in query_params:

        key_lower = key.lower()

        # Remove existing af_ad and af_adset.
        # The selected values will be added below.
        if key_lower in override_names:
            continue

        # Avoid duplicate tracking parameters
        if key_lower in required_names:

            if key_lower in seen_names:
                continue

            seen_names.add(key_lower)

        updated_params.append((key, value))

    # Add selected values and missing tracking macros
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

    # Standard attribution macros
    parameters.update(TRACKING_MACROS)

    # Selected creative size -> af_ad
    if creative_size:
        parameters["af_ad"] = creative_size

    # Selected Delivery POC -> af_adset
    if delivery_poc:
        parameters["af_adset"] = delivery_poc

    # Campaign -> c
    if campaign:
        parameters["c"] = campaign

    return update_url_parameters(link, parameters)


# --------------------------------------------------
# PUBLISHER MACROS
# --------------------------------------------------

def apply_publisher_macros(link, publisher, publisher_macros):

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
                    m.group(1) +
                    macro + "=" +
                    quote_plus(publisher)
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

def apply_angel_one_logic(link, campaign, pid):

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

    # Replace PID if it already exists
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

    # Angel One campaign logic
    link = apply_angel_one_logic(
        link,
        campaign,
        pid
    )

    # Add or update all tracking parameters
    link = apply_tracking_macros(
        link,
        campaign,
        delivery_poc,
        creative_size
    )

    return link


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

    campaigns = sorted(
        df["Campaign"].dropna().astype(str).unique()
    )

    oses = sorted(
        df["os"].dropna().astype(str).unique()
    )

    final_links = []

    if request.method == "POST":

        campaign = request.form.get(
            "campaign", ""
        ).strip()

        os_vals = request.form.getlist("os")

        pid_inputs = [
            p.strip()
            for p in request.form.get("pid", "").split(",")
            if p.strip()
        ]

        publisher = request.form.get(
            "publisher", ""
        ).strip()

        # Read selected Delivery POC
        delivery_poc = request.form.get(
            "delivery_poc", ""
        ).strip()

        # Read selected Creative Size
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
                (df["Campaign"].astype(str) == campaign) &
                (df["os"].astype(str).isin(os_vals))
            ]

            if row_matches.empty:

                final_links.append(
                    "No matching campaign and OS found."
                )

            else:

                generated_set = set()

                # ------------------------------------------
                # SPECIAL LINKS
                # ------------------------------------------

                for lt in ["Onelink CTA", "Onelink vta", "CTV"]:

                    if lt not in selected_link_types:
                        continue

                    base_link = ""
                    row_ref = None

                    for _, row in row_matches.iterrows():

                        value = row.get(lt, "")

                        if value:
                            base_link = str(value).strip()
                            row_ref = row
                            break

                    if not base_link:
                        continue

                    publisher_macros = str(
                        row_ref.get("Publisher name", "")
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

                # ------------------------------------------
                # NORMAL LINKS
                # ------------------------------------------

                for _, row in row_matches.iterrows():

                    os_val = str(row.get("os", "")).strip()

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

                            key = (lt, os_val, pid)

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
                                f"{lt} (OS: {os_val}, PID: {pid}): {link}"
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
