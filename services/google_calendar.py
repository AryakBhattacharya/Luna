import datetime
import tzlocal

from googleapiclient.discovery import build
from services.google_auth import get_credentials


class GoogleCalendarService:

    def __init__(self):
        creds = get_credentials()
        self.service = build("calendar", "v3", credentials=creds)

    def create_event(self, title="New Event", start_time=None, duration_minutes=60):
        try:
            local_tz = tzlocal.get_localzone()
            if start_time is None:
                start_time = datetime.datetime.now(local_tz) + datetime.timedelta(minutes=5)
            elif start_time.tzinfo is None:
                start_time = start_time.replace(tzinfo=local_tz)

            end_time = start_time + datetime.timedelta(minutes=int(duration_minutes))

            event = {
                "summary": title,
                "start": {
                    "dateTime": start_time.isoformat(),
                    "timeZone": str(local_tz),
                },
                "end": {
                    "dateTime": end_time.isoformat(),
                    "timeZone": str(local_tz),
                },
            }

            self.service.events().insert(
                calendarId="primary",
                body=event
            ).execute()

            return f"Event '{title}' set for {start_time.strftime('%A %I:%M %p')}."

        except Exception as e:
            return f"Failed to create event: {str(e)}"

    def list_events(self, days_ahead=7, max_results=10):
        try:
            local_tz = tzlocal.get_localzone()
            now = datetime.datetime.now(local_tz)
            time_max = now + datetime.timedelta(days=int(days_ahead))

            events_result = self.service.events().list(
                calendarId="primary",
                timeMin=now.isoformat(),
                timeMax=time_max.isoformat(),
                maxResults=int(max_results),
                singleEvents=True,
                orderBy="startTime",
            ).execute()

            items = events_result.get("items", [])
            if not items:
                return f"No upcoming events in the next {days_ahead} day(s)."

            lines = []
            for ev in items:
                start = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date", "")
                summary = ev.get("summary", "Untitled")
                lines.append(f"- {summary} ({start})")
            return "Upcoming events:\n" + "\n".join(lines)
        except Exception as e:
            return f"Failed to list events: {str(e)}"

    def delete_event(self, query: str):
        try:
            local_tz = tzlocal.get_localzone()
            now = datetime.datetime.now(local_tz)
            events_result = self.service.events().list(
                calendarId="primary",
                timeMin=now.isoformat(),
                q=query,
                maxResults=5,
                singleEvents=True,
                orderBy="startTime",
            ).execute()

            items = events_result.get("items", [])
            if not items:
                return f"No upcoming event matching '{query}' found."

            target = items[0]
            self.service.events().delete(calendarId="primary", eventId=target["id"]).execute()
            return f"Deleted event '{target.get('summary', query)}'."
        except Exception as e:
            return f"Failed to delete event: {str(e)}"

    def update_event(self, query: str, new_title: str = None, new_start_time=None, new_duration_minutes: int = None):
        try:
            local_tz = tzlocal.get_localzone()
            now = datetime.datetime.now(local_tz)
            events_result = self.service.events().list(
                calendarId="primary",
                timeMin=now.isoformat(),
                q=query,
                maxResults=5,
                singleEvents=True,
                orderBy="startTime",
            ).execute()

            items = events_result.get("items", [])
            if not items:
                return f"No upcoming event matching '{query}' found."

            target = items[0]
            if new_title:
                target["summary"] = new_title

            if new_start_time is not None:
                if new_start_time.tzinfo is None:
                    new_start_time = new_start_time.replace(tzinfo=local_tz)
                dur = int(new_duration_minutes) if new_duration_minutes else 60
                end_time = new_start_time + datetime.timedelta(minutes=dur)
                target["start"] = {"dateTime": new_start_time.isoformat(), "timeZone": str(local_tz)}
                target["end"] = {"dateTime": end_time.isoformat(), "timeZone": str(local_tz)}

            updated = self.service.events().update(
                calendarId="primary",
                eventId=target["id"],
                body=target,
            ).execute()
            return f"Updated event '{updated.get('summary', query)}'."
        except Exception as e:
            return f"Failed to update event: {str(e)}"
