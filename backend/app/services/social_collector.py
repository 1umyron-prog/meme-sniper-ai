from dataclasses import dataclass

import httpx


GDELT_DOC_URL = (
    "https://api.gdeltproject.org/"
    "api/v2/doc/doc"
)

GDELT_TIMEOUT_SECONDS = 20.0


@dataclass
class SocialCollection:
    """
    Normalized social/web activity returned by external
    providers before being saved as a SocialSnapshot.

    None:
        Source was unavailable or could not be measured.

    Zero:
        Source was successfully checked and returned
        zero matching mentions.
    """

    web_mentions: int | None = None
    x_mentions: int | None = None
    reddit_mentions: int | None = None
    telegram_mentions: int | None = None

    engagement_count: int | None = None

    web_available: bool = False
    x_available: bool = False
    reddit_available: bool = False
    telegram_available: bool = False

    errors: list[str] | None = None


async def collect_social_activity(
    *,
    token_address: str,
    symbol: str | None,
    name: str | None,
) -> SocialCollection:
    """
    Collect external social/web activity for a token.

    Current providers:

    - Web/news: GDELT DOC 2.0
    - X: not configured yet
    - Reddit: not configured yet
    - Telegram: not configured yet
    """

    errors: list[str] = []

    # ==================================================
    # WEB / GDELT
    # ==================================================

    web_mentions = None
    web_available = False

    try:
        web_mentions = await _collect_gdelt_mentions(
            token_address=token_address,
            symbol=symbol,
            name=name,
        )

        web_available = True

    except Exception as error:
        errors.append(
            "GDELT: "
            + str(error)
        )

    # ==================================================
    # X
    # ==================================================

    x_mentions = None
    x_available = False

    # ==================================================
    # REDDIT
    # ==================================================

    reddit_mentions = None
    reddit_available = False

    # ==================================================
    # TELEGRAM
    # ==================================================

    telegram_mentions = None
    telegram_available = False

    # ==================================================
    # ENGAGEMENT
    # ==================================================
    #
    # GDELT gives us article/coverage counts, not the
    # social engagement metrics we ultimately want.
    #
    # Engagement stays UNKNOWN rather than fake zero.
    # ==================================================

    engagement_count = None

    return SocialCollection(
        web_mentions=web_mentions,
        x_mentions=x_mentions,
        reddit_mentions=reddit_mentions,
        telegram_mentions=telegram_mentions,
        engagement_count=engagement_count,
        web_available=web_available,
        x_available=x_available,
        reddit_available=reddit_available,
        telegram_available=telegram_available,
        errors=errors,
    )


async def _collect_gdelt_mentions(
    *,
    token_address: str,
    symbol: str | None,
    name: str | None,
) -> int:
    """
    Count matching GDELT articles from approximately
    the last hour.

    TimelineVolRaw returns actual matching article counts.

    We sum the timeline buckets returned by GDELT.

    A successful query with no matches returns zero.
    """

    query = _build_gdelt_query(
        token_address=token_address,
        symbol=symbol,
        name=name,
    )

    params = {
        "query": query,
        "mode": "TimelineVolRaw",
        "format": "json",
        "timespan": "1h",
    }

    headers = {
        "User-Agent": (
            "MemeSniperAI/0.1 "
            "social-attention-research"
        )
    }

    async with httpx.AsyncClient(
        timeout=GDELT_TIMEOUT_SECONDS,
        follow_redirects=True,
        headers=headers,
    ) as client:
        response = await client.get(
            GDELT_DOC_URL,
            params=params,
        )

        response.raise_for_status()

        content_type = (
            response.headers.get(
                "content-type",
                "",
            )
        ).lower()

        if (
            "json"
            not in content_type
        ):
            raise RuntimeError(
                "GDELT returned non-JSON response"
            )

        try:
            payload = response.json()

        except ValueError as error:
            raise RuntimeError(
                "GDELT returned invalid JSON"
            ) from error

    if not isinstance(
        payload,
        dict,
    ):
        raise RuntimeError(
            "Unexpected GDELT response format"
        )

    timeline = payload.get(
        "timeline"
    )

    if not timeline:
        return 0

    if not isinstance(
        timeline,
        list,
    ):
        raise RuntimeError(
            "Unexpected GDELT timeline format"
        )

    total_mentions = 0

    # TimelineVolRaw responses normally contain
    # one primary series with data entries:
    #
    # {
    #   "date": "...",
    #   "value": ...
    # }
    #
    # We only use the first series so we do not
    # accidentally double-count alternate series.
    series = timeline[0]

    if not isinstance(
        series,
        dict,
    ):
        return 0

    data = (
        series.get("data")
        or []
    )

    if not isinstance(
        data,
        list,
    ):
        return 0

    for entry in data:
        if not isinstance(
            entry,
            dict,
        ):
            continue

        value = entry.get(
            "value"
        )

        try:
            numeric_value = float(
                value
            )

        except (
            TypeError,
            ValueError,
        ):
            continue

        if numeric_value > 0:
            total_mentions += int(
                round(
                    numeric_value
                )
            )

    return max(
        0,
        total_mentions,
    )


def _build_gdelt_query(
    *,
    token_address: str,
    symbol: str | None,
    name: str | None,
) -> str:
    """
    Build a conservative GDELT query.

    Meme-token symbols can be extremely ambiguous.

    Examples:

    CAT
    DOG
    crazy
    lion

    Searching those symbols alone would produce large
    numbers of unrelated articles.

    We therefore prefer:

    1. exact project name
    2. token address
    3. crypto/Solana context

    The symbol is only used when it is reasonably
    distinctive.
    """

    identity_terms = []

    clean_name = _clean_text(
        name
    )

    clean_symbol = _clean_text(
        symbol
    )

    clean_address = _clean_text(
        token_address
    )

    if clean_name:
        identity_terms.append(
            f'"{clean_name}"'
        )

    if clean_address:
        identity_terms.append(
            f'"{clean_address}"'
        )

    # Avoid generic tiny tickers producing unrelated
    # web results.
    if (
        clean_symbol
        and len(clean_symbol) >= 5
        and clean_symbol.lower()
        != (
            clean_name
            or ""
        ).lower()
    ):
        identity_terms.append(
            f'"{clean_symbol}"'
        )

    if not identity_terms:
        raise ValueError(
            "No usable token identity available"
        )

    if len(identity_terms) == 1:
        identity_query = (
            identity_terms[0]
        )

    else:
        identity_query = (
            "("
            + " OR ".join(
                identity_terms
            )
            + ")"
        )

    context_query = (
        "("
        "solana"
        " OR crypto"
        " OR cryptocurrency"
        ' OR "meme coin"'
        " OR memecoin"
        " OR token"
        ")"
    )

    return (
        identity_query
        + " "
        + context_query
    )


def _clean_text(
    value: str | None,
) -> str | None:
    if value is None:
        return None

    value = (
        str(value)
        .replace('"', " ")
        .replace("\n", " ")
        .replace("\r", " ")
        .strip()
    )

    value = " ".join(
        value.split()
    )

    if not value:
        return None

    return value