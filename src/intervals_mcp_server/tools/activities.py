"""
Activity-related MCP tools for Intervals.icu.

This module contains tools for retrieving and managing athlete activities.
"""

import base64
import binascii
import gzip
from datetime import datetime, timedelta
from urllib.parse import quote
from pathlib import Path
from typing import Any, Literal
import zlib

from intervals_mcp_server.api.client import (
    download_activity_fit_file,
    make_intervals_request,
    upload_activity_fit_file,
)
from intervals_mcp_server.config import get_config
from intervals_mcp_server.tools.gear import (
    resolve_gear_for_activity,
    resolve_gear_for_activities,
)
from intervals_mcp_server.utils.formatting import (
    format_activity_message,
    format_activity_summary,
    format_fit_download_result,
    format_fit_transfer_error,
    format_fit_upload_result,
    format_intervals,
)
from intervals_mcp_server.utils.validation import resolve_athlete_id, resolve_date_params

# Import mcp instance from shared module for tool registration
from intervals_mcp_server.mcp_instance import mcp  # noqa: F401

config = get_config()


def _parse_activities_from_result(result: Any) -> list[dict[str, Any]]:
    """Extract a list of activity dictionaries from the API result."""
    activities: list[dict[str, Any]] = []

    if isinstance(result, list):
        activities = [item for item in result if isinstance(item, dict)]
    elif isinstance(result, dict):
        # Result is a single activity or a container
        for _key, value in result.items():
            if isinstance(value, list):
                activities = [item for item in value if isinstance(item, dict)]
                break
        # If no list was found but the dict has typical activity fields, treat it as a single activity
        if not activities and any(key in result for key in ["name", "startTime", "distance"]):
            activities = [result]

    return activities


def _filter_named_activities(activities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter out unnamed activities from the list."""
    return [
        activity
        for activity in activities
        if activity.get("name") and activity.get("name") != "Unnamed"
    ]


async def _fetch_more_activities(
    athlete_id: str,
    start_date: str,
    api_key: str | None,
    api_limit: int,
) -> list[dict[str, Any]]:
    """Fetch additional activities from an earlier date range."""
    oldest_date = datetime.fromisoformat(start_date)
    older_start_date = (oldest_date - timedelta(days=60)).strftime("%Y-%m-%d")
    older_end_date = (oldest_date - timedelta(days=1)).strftime("%Y-%m-%d")

    if older_start_date >= older_end_date:
        return []

    more_params = {
        "oldest": older_start_date,
        "newest": older_end_date,
        "limit": api_limit,
    }
    more_result = await make_intervals_request(
        url=f"/athlete/{athlete_id}/activities",
        api_key=api_key,
        params=more_params,
    )

    if isinstance(more_result, list):
        return _filter_named_activities(more_result)
    return []


def _format_activities_response(
    activities: list[dict[str, Any]],
    athlete_id: str,
    include_unnamed: bool,
) -> str:
    """Format the activities response based on the results."""
    if not activities:
        if include_unnamed:
            return (
                f"No valid activities found for athlete {athlete_id} in the specified date range."
            )
        return f"No named activities found for athlete {athlete_id} in the specified date range. Try with include_unnamed=True to see all activities."

    # Format the output
    activities_summary = "Activities:\n\n"
    for activity in activities:
        if isinstance(activity, dict):
            activities_summary += format_activity_summary(activity) + "\n"
        else:
            activities_summary += f"Invalid activity format: {activity}\n\n"

    return activities_summary


@mcp.tool()
async def get_activities(  # pylint: disable=too-many-arguments,too-many-return-statements,too-many-branches,too-many-positional-arguments
    athlete_id: str | None = None,
    api_key: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 10,
    include_unnamed: bool = False,
) -> str:
    """Get a list of activities for an athlete from Intervals.icu

    Args:
        athlete_id: The Intervals.icu athlete ID (optional, will use ATHLETE_ID from .env if not provided)
        api_key: The Intervals.icu API key (optional, will use API_KEY from .env if not provided)
        start_date: Start date in YYYY-MM-DD format (optional, defaults to 30 days ago)
        end_date: End date in YYYY-MM-DD format (optional, defaults to today)
        limit: Maximum number of activities to return (optional, defaults to 10)
        include_unnamed: Whether to include unnamed activities (optional, defaults to False)
    """
    # Resolve athlete ID and date parameters
    athlete_id_to_use, error_msg = resolve_athlete_id(athlete_id, config.athlete_id)
    if error_msg:
        return error_msg

    start_date, end_date = resolve_date_params(start_date, end_date)

    # Fetch more activities if we need to filter out unnamed ones
    api_limit = limit * 3 if not include_unnamed else limit

    # Call the Intervals.icu API
    params = {"oldest": start_date, "newest": end_date, "limit": api_limit}
    result = await make_intervals_request(
        url=f"/athlete/{athlete_id_to_use}/activities", api_key=api_key, params=params
    )

    # Check for error
    if isinstance(result, dict) and "error" in result:
        error_message = result.get("message", "Unknown error")
        return f"Error fetching activities: {error_message}"

    if not result:
        return f"No activities found for athlete {athlete_id_to_use} in the specified date range."

    # Parse activities from result
    activities = _parse_activities_from_result(result)

    if not activities:
        return f"No valid activities found for athlete {athlete_id_to_use} in the specified date range."

    # Filter and fetch more if needed
    if not include_unnamed:
        activities = _filter_named_activities(activities)

        # If we don't have enough named activities, try to fetch more
        if len(activities) < limit:
            more_activities = await _fetch_more_activities(
                athlete_id_to_use, start_date, api_key, api_limit
            )
            activities.extend(more_activities)

    # Limit to requested count
    activities = activities[:limit]

    # Resolve gear names (in-place injection of `_resolved_gear_name`)
    await resolve_gear_for_activities(
        activities, athlete_id=athlete_id_to_use, api_key=api_key
    )

    return _format_activities_response(activities, athlete_id_to_use, include_unnamed)


@mcp.tool()
async def delete_activity(activity_id: str, api_key: str | None = None) -> str:
    """Permanently delete an activity from Intervals.icu. This cannot be undone."""
    activity_id = activity_id.strip()
    if (
        not activity_id
        or activity_id in {".", ".."}
        or "/" in activity_id
        or "\\" in activity_id
    ):
        return "Error: A valid activity ID is required."

    result = await make_intervals_request(
        url=f"/activity/{quote(activity_id, safe='')}",
        api_key=api_key,
        method="DELETE",
    )
    if isinstance(result, dict) and "error" in result:
        return f"Error deleting activity: {result.get('message', 'Unknown error')}"
    return f"Successfully deleted activity {activity_id}."


@mcp.tool()
async def get_activity_details(activity_id: str, api_key: str | None = None) -> str:
    """Get detailed information for a specific activity from Intervals.icu

    Args:
        activity_id: The Intervals.icu activity ID
        api_key: The Intervals.icu API key (optional, will use API_KEY from .env if not provided)
    """
    # Call the Intervals.icu API
    result = await make_intervals_request(url=f"/activity/{activity_id}", api_key=api_key)

    if isinstance(result, dict) and "error" in result:
        error_message = result.get("message", "Unknown error")
        return f"Error fetching activity details: {error_message}"

    # Format the response
    if not result:
        return f"No details found for activity {activity_id}."

    # If result is a list, use the first item if available
    activity_data = result[0] if isinstance(result, list) and result else result
    if not isinstance(activity_data, dict):
        return f"Invalid activity format for activity {activity_id}."

    # Resolve gear name (uses configured athlete_id via ATHLETE_ID env var)
    await resolve_gear_for_activity(activity_data, api_key=api_key)

    # Return a more detailed view of the activity
    detailed_view = format_activity_summary(activity_data)

    # Add additional details if available
    if "zones" in activity_data:
        zones = activity_data["zones"]
        detailed_view += "\nPower Zones:\n"
        for zone in zones.get("power", []):
            detailed_view += f"Zone {zone.get('number')}: {zone.get('secondsInZone')} seconds\n"

        detailed_view += "\nHeart Rate Zones:\n"
        for zone in zones.get("hr", []):
            detailed_view += f"Zone {zone.get('number')}: {zone.get('secondsInZone')} seconds\n"

    return detailed_view


@mcp.tool()
async def get_activity_intervals(activity_id: str, api_key: str | None = None) -> str:
    """Get interval data for a specific activity from Intervals.icu

    This endpoint returns detailed metrics for each interval in an activity, including power, heart rate,
    cadence, speed, and environmental data. It also includes grouped intervals if applicable.

    Args:
        activity_id: The Intervals.icu activity ID
        api_key: The Intervals.icu API key (optional, will use API_KEY from .env if not provided)
    """
    # Call the Intervals.icu API
    result = await make_intervals_request(url=f"/activity/{activity_id}/intervals", api_key=api_key)

    if isinstance(result, dict) and "error" in result:
        error_message = result.get("message", "Unknown error")
        return f"Error fetching intervals: {error_message}"

    # Format the response
    if not result:
        return f"No interval data found for activity {activity_id}."

    # If the result is empty or doesn't contain expected fields
    if not isinstance(result, dict) or not any(
        key in result for key in ["icu_intervals", "icu_groups"]
    ):
        return f"No interval data or unrecognized format for activity {activity_id}."

    # Format the intervals data
    return format_intervals(result)


@mcp.tool()
async def get_activity_streams(
    activity_id: str,
    api_key: str | None = None,
    stream_types: str | None = None,
) -> str:
    """Get stream data for a specific activity from Intervals.icu

    This endpoint returns time-series data for an activity, including metrics like power, heart rate,
    cadence, altitude, distance, temperature, and velocity data.

    Args:
        activity_id: The Intervals.icu activity ID
        api_key: The Intervals.icu API key (optional, will use API_KEY from .env if not provided)
        stream_types: Comma-separated list of stream types to retrieve (optional, defaults to all available types)
                     Available types: time, watts, heartrate, cadence, altitude, distance,
                     core_temperature, skin_temperature, velocity_smooth
    """
    # Build query parameters
    params = {}
    if stream_types:
        params["types"] = stream_types
    else:
        # Default to common stream types if none specified
        params["types"] = "time,watts,heartrate,cadence,altitude,distance,velocity_smooth"

    # Call the Intervals.icu API
    result = await make_intervals_request(
        url=f"/activity/{activity_id}/streams",
        api_key=api_key,
        params=params,
    )

    if isinstance(result, dict) and "error" in result:
        error_message = result.get("message", "Unknown error")
        return f"Error fetching activity streams: {error_message}"

    # Format the response
    if not result:
        return f"No stream data found for activity {activity_id}."

    # Ensure result is a list
    streams = result if isinstance(result, list) else []

    if not streams:
        return f"No stream data found for activity {activity_id}."

    # Format the streams data
    streams_summary = f"Activity Streams for {activity_id}:\n\n"

    for stream in streams:
        if not isinstance(stream, dict):
            continue

        stream_type = stream.get("type", "unknown")
        stream_name = stream.get("name", stream_type)
        data = stream.get("data", [])
        value_type = stream.get("valueType", "")

        streams_summary += f"Stream: {stream_name} ({stream_type})\n"
        streams_summary += f"  Value Type: {value_type}\n"
        streams_summary += f"  Data Points: {len(data)}\n"

        # Show first few and last few data points for preview
        if data:
            if len(data) <= 10:
                streams_summary += f"  Values: {data}\n"
            else:
                preview_start = data[:5]
                preview_end = data[-5:]
                streams_summary += f"  First 5 values: {preview_start}\n"
                streams_summary += f"  Last 5 values: {preview_end}\n"

        streams_summary += "\n"

    return streams_summary


@mcp.tool()
async def get_activity_messages(activity_id: str, api_key: str | None = None) -> str:
    """Get messages (notes/comments) for a specific activity from Intervals.icu

    Args:
        activity_id: The Intervals.icu activity ID
        api_key: The Intervals.icu API key (optional, will use API_KEY from .env if not provided)
    """
    result = await make_intervals_request(
        url=f"/activity/{activity_id}/messages",
        api_key=api_key,
    )

    if isinstance(result, dict) and "error" in result:
        error_message = result.get("message", "Unknown error")
        return f"Error fetching activity messages: {error_message}"

    if not result:
        return f"No messages found for activity {activity_id}."

    messages = result if isinstance(result, list) else []
    if not messages:
        return f"No messages found for activity {activity_id}."

    output = f"Messages for activity {activity_id}:\n\n"
    for msg in messages:
        if isinstance(msg, dict):
            output += format_activity_message(msg) + "\n\n"

    return output


@mcp.tool()
async def add_activity_message(
    activity_id: str,
    content: str,
    api_key: str | None = None,
) -> str:
    """Add a message (note/comment) to an activity on Intervals.icu

    Args:
        activity_id: The Intervals.icu activity ID
        content: The message text to add
        api_key: The Intervals.icu API key (optional, will use API_KEY from .env if not provided)
    """
    result = await make_intervals_request(
        url=f"/activity/{activity_id}/messages",
        api_key=api_key,
        method="POST",
        data={"content": content},
    )

    if isinstance(result, dict) and "error" in result:
        error_message = result.get("message", "Unknown error")
        return f"Error adding message to activity: {error_message}"

    if not result or not isinstance(result, dict):
        return "Error: Unexpected response when adding message."

    msg_id = result.get("id")
    if msg_id is not None:
        return f"Successfully added message (ID: {msg_id}) to activity {activity_id}."
    return f"Message appears to have been added to activity {activity_id}, but no ID was returned. Please verify manually."


def _is_fit_filename(filename: str) -> bool:
    """Return whether a filename has a supported FIT extension."""
    lowered = filename.lower()
    return lowered.endswith(".fit") or lowered.endswith(".fit.gz")


def _is_fit_payload(file_content: bytes) -> bool:
    """Check the FIT signature, including gzip-compressed FIT files."""
    fit_content = file_content
    if file_content.startswith(b"\x1f\x8b"):
        try:
            fit_content = gzip.decompress(file_content)
        except (OSError, EOFError, zlib.error):
            return False
    return len(fit_content) >= 12 and fit_content[8:12] == b".FIT"


def _fit_api_error(operation: str, result: dict[str, Any]) -> str:
    """Format an API-client error consistently for FIT transfer tools."""
    message = result.get("message", "Unknown API error")
    status_code = result.get("status_code")
    return format_fit_transfer_error(
        operation,
        str(message),
        status_code if isinstance(status_code, int) else None,
    )


@mcp.tool()
async def download_activity_fit(
    activity_id: str,
    api_key: str | None = None,
    output_path: str | None = None,
    return_format: Literal["auto", "base64", "metadata"] = "auto",
) -> str:
    """Download an activity's original FIT file.

    The default output is base64 in a JSON string. Set output_path to save the
    FIT bytes locally; return_format can be "base64" or "metadata".
    """
    activity_id = activity_id.strip()
    if not activity_id:
        return format_fit_transfer_error("download_fit_file", "activity_id is required.")
    if return_format not in {"auto", "base64", "metadata"}:
        return format_fit_transfer_error(
            "download_fit_file",
            "return_format must be 'auto', 'base64', or 'metadata'.",
        )
    if output_path is not None and not output_path.strip():
        return format_fit_transfer_error("download_fit_file", "output_path cannot be empty.")

    result = await download_activity_fit_file(activity_id, api_key=api_key)
    if isinstance(result, dict) and result.get("error"):
        return _fit_api_error("download_fit_file", result)
    if not isinstance(result, bytes):
        return format_fit_transfer_error(
            "download_fit_file", "The API returned an unexpected non-binary response."
        )
    if not _is_fit_payload(result):
        return format_fit_transfer_error(
            "download_fit_file", "The activity's original file is not a valid FIT file."
        )

    if output_path is not None:
        try:
            Path(output_path).write_bytes(result)
        except OSError as error:
            return format_fit_transfer_error(
                "download_fit_file", f"Could not write output file: {error}"
            )

    output_mode = return_format
    if output_mode == "auto":
        output_mode = "metadata" if output_path is not None else "base64"

    filename = Path(output_path).name if output_path is not None else f"activity_{activity_id}.fit"
    data_base64 = base64.b64encode(result).decode("ascii") if output_mode == "base64" else None
    return format_fit_download_result(
        activity_id=activity_id,
        filename=filename,
        size_bytes=len(result),
        data_base64=data_base64,
        output_path=output_path,
    )


@mcp.tool()
async def upload_activity_fit(
    file_path: str | None = None,
    file_base64: str | None = None,
    filename: str | None = None,
    athlete_id: str | None = None,
    api_key: str | None = None,
    query_params: dict[str, str | int | float | bool] | None = None,
) -> str:
    """Upload a local FIT file or a base64-encoded FIT payload to Intervals.icu."""
    if bool(file_path) == bool(file_base64):
        return format_fit_transfer_error(
            "upload_fit_file", "Provide exactly one of file_path or file_base64."
        )

    if file_path:
        input_path = Path(file_path)
        if not input_path.is_file():
            return format_fit_transfer_error(
                "upload_fit_file", f"FIT file does not exist: {file_path}"
            )
        filename = input_path.name
        try:
            file_content = input_path.read_bytes()
        except OSError as error:
            return format_fit_transfer_error(
                "upload_fit_file", f"Could not read FIT file: {error}"
            )
    else:
        if not filename:
            return format_fit_transfer_error(
                "upload_fit_file", "filename is required when file_base64 is provided."
            )
        try:
            file_content = base64.b64decode(file_base64 or "", validate=True)
        except (binascii.Error, ValueError):
            return format_fit_transfer_error(
                "upload_fit_file", "file_base64 must contain valid base64 data."
            )

    if filename is None or not _is_fit_filename(filename):
        return format_fit_transfer_error(
            "upload_fit_file", "filename must end in .fit or .fit.gz."
        )
    if not _is_fit_payload(file_content):
        return format_fit_transfer_error(
            "upload_fit_file", "The supplied payload is not a valid FIT file."
        )
    if query_params is not None and any(
        not key or not isinstance(value, (str, int, float, bool))
        for key, value in query_params.items()
    ):
        return format_fit_transfer_error(
            "upload_fit_file",
            "query_params must use non-empty keys and scalar string, number, or boolean values.",
        )

    athlete_id_to_use, error_message = resolve_athlete_id(athlete_id, config.athlete_id)
    if error_message:
        return format_fit_transfer_error("upload_fit_file", error_message)

    result = await upload_activity_fit_file(
        athlete_id=athlete_id_to_use,
        filename=filename,
        file_content=file_content,
        api_key=api_key,
        params=query_params,
    )
    if isinstance(result, dict) and result.get("error"):
        return _fit_api_error("upload_fit_file", result)
    if not isinstance(result, (dict, list)):
        return format_fit_transfer_error(
            "upload_fit_file", "The API returned an unexpected response."
        )
    return format_fit_upload_result(filename, len(file_content), result)
