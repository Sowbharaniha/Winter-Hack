import random
from datetime import datetime, timedelta, timezone

from fog_engine import assess_train_risk, fog_intensity_from_visibility


TRAINS = [
    {
        "train_id": "12675",
        "train_name": "Coimbatore Express",
        "source": "Chennai",
        "destination": "Coimbatore",
        "route_stops": ["Chennai", "Katpadi", "Salem", "Erode", "Coimbatore"],
    },
    {
        "train_id": "12674",
        "train_name": "Cheran Express",
        "source": "Coimbatore",
        "destination": "Chennai",
        "route_stops": ["Coimbatore", "Erode", "Salem", "Katpadi", "Chennai"],
    },
    {
        "train_id": "12671",
        "train_name": "Nilgiri Express",
        "source": "Chennai",
        "destination": "Mettupalayam",
        "route_stops": ["Chennai", "Katpadi", "Salem", "Erode", "Mettupalayam"],
    },
    {
        "train_id": "12678",
        "train_name": "Intercity Express",
        "source": "Chennai",
        "destination": "Bengaluru",
        "route_stops": ["Chennai", "Katpadi", "Jolarpettai", "Bengaluru"],
    },
    {
        "train_id": "12680",
        "train_name": "Kovai Express",
        "source": "Coimbatore",
        "destination": "Chennai",
        "route_stops": ["Coimbatore", "Tiruppur", "Salem", "Chennai"],
    },
    {
        "train_id": "16127",
        "train_name": "Guruvayur Express",
        "source": "Chennai",
        "destination": "Coimbatore",
        "route_stops": ["Chennai", "Villupuram", "Salem", "Coimbatore"],
    },
    {
        "train_id": "12688",
        "train_name": "Dehradun Express",
        "source": "Madurai",
        "destination": "Chennai",
        "route_stops": ["Madurai", "Tiruchirappalli", "Villupuram", "Chennai"],
    },
    {
        "train_id": "12686",
        "train_name": "Mangalore Express",
        "source": "Chennai",
        "destination": "Mangaluru",
        "route_stops": ["Chennai", "Salem", "Erode", "Mangaluru"],
    },
]


def generate_train_event():
    train = random.choice(TRAINS)
    return _generate_event(train)


def generate_train_events():
    return [_generate_event(train) for train in TRAINS]


def _generate_event(train):
    now = datetime.now(timezone.utc)
    visibility = random.randint(60, 1400)
    if visibility <= 100:
        weather_condition = "HEAVY_FOG"
    elif visibility <= 200:
        weather_condition = "FOGGY"
    elif visibility <= 500:
        weather_condition = "MIST"
    else:
        weather_condition = random.choices(
            ["CLEAR", "RAIN"], weights=[9, 1], k=1
        )[0]

    if visibility <= 150:
        track_condition = random.choices(
            ["DAMP", "RESTRICTED"], weights=[2, 8], k=1
        )[0]
    else:
        track_condition = random.choices(
            ["NORMAL", "DAMP"], weights=[8, 2], k=1
        )[0]

    delay_minutes = random.choices(
        [0, 3, 7, 12, 20, 35, 50], weights=[3, 3, 3, 2, 2, 1, 1], k=1
    )[0]
    scheduled_arrival = now + timedelta(minutes=random.randint(20, 150))
    platform_number = random.randint(1, 8)

    event = {
        "train_id": train["train_id"],
        "train_name": train["train_name"],
        "source": train["source"],
        "destination": train["destination"],
        "location": random.choice(train["route_stops"]),
        "route_stops": list(train["route_stops"]),
        "speed": random.randint(30, 110),
        "visibility": visibility,
        "fog_intensity": fog_intensity_from_visibility(visibility),
        "temperature": round(random.uniform(-2, 18), 1),
        "humidity": random.randint(55, 100),
        "timestamp": now.isoformat(timespec="seconds"),
        "scheduled_arrival": scheduled_arrival.isoformat(timespec="minutes"),
        "estimated_arrival": (
            scheduled_arrival + timedelta(minutes=delay_minutes)
        ).isoformat(timespec="minutes"),
        "delay_minutes": delay_minutes,
        "schedule_buffer_minutes": random.randint(2, 20),
        "platform_number": platform_number,
        "platform_available": random.random() > 0.12,
        "weather_condition": weather_condition,
        "track_condition": track_condition,
    }
    event["risk_assessment"] = assess_train_risk(event)
    event["operational_status"] = event["risk_assessment"]["status"]
    return event
