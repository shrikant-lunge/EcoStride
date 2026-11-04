from flask import Flask, jsonify, request, render_template, send_file
from flask_cors import CORS
import sys
import os
import math
from datetime import datetime, timezone
from dotenv import load_dotenv
from pathlib import Path

# Load environment variables
load_dotenv(dotenv_path=Path(__file__).resolve().with_name('.env'))

BASE_DIR = Path(__file__).resolve().parent

# Support both `python app.py` from backend/ and package imports from the
# repository root (for example, `gunicorn backend.wsgi:app`).
if __package__ in (None, ""):
    sys.path.insert(0, str(BASE_DIR.parent))
    sys.path.insert(0, str(BASE_DIR))

app = Flask(
    __name__,
    template_folder=BASE_DIR / "templates",
    static_folder=BASE_DIR / "static",
)
app.config['MAX_CONTENT_LENGTH'] = int(os.getenv('MAX_CONTENT_LENGTH', 1 * 1024 * 1024))

# Configure CORS from an allowlist instead of accepting arbitrary origins.
allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        'ALLOWED_ORIGINS',
        'http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000,https://map-aqi.vercel.app'
    ).split(',')
    if origin.strip()
]
CORS(app, 
     resources={
         r"/api/*": {
             "origins": allowed_origins,
             "origins": [
                 "http://localhost:5173",
                 "http://localhost:5173/login",
                 "http://localhost:3000",
                 "http://127.0.0.1:5173",
                 "http://127.0.0.1:3000",
                 "http://localhost:5000",
                 "http://127.0.0.1:5000",
		 "https://map-aqi.vercel.app/",
                 "https://map-aqi.vercel.app",

             ],
             "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
             "allow_headers": ["Content-Type", "Authorization"],
             "supports_credentials": True,
             "max_age": 3600
         }
     }
)

from backend.models.forecasting import AQIForecaster
from backend.models.routing import RoutePlanner
from backend.models.pune_locations import find_pune_locations
from backend.models.health_advisory import HealthAdvisor
from backend.models.policy_analysis import PolicySimulator
from backend.auth import (
    initialize_firebase, verify_google_token, user_exists,
    get_user_data, create_user, update_user_profile, get_user_by_email
)
from backend.background_tasks import start_background_tasks
from backend.services.green_impact_observations import capture_observation_async
from backend.services.green_impact_aggregation import SEGMENTS_PATH

PLANTATION_PLANS_PATH = "greenImpact/plantationPlans"
REVIEWER_ROLES = {"admin", "reviewer", "superadmin"}


def get_authenticated_user():
    """Return the Firebase identity for a bearer-authenticated request."""
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    return verify_google_token(header[7:].strip())


def get_reviewer_identity():
    """Return verified Firebase claims when the token has an approved reviewer role."""
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        from firebase_admin import auth as fb_auth

        claims = fb_auth.verify_id_token(header[7:].strip())
        role = claims.get("role")
        if claims.get("admin") is True or role in REVIEWER_ROLES:
            return claims
    except Exception as error:
        print(f"Reviewer token verification failed: {type(error).__name__}")
    return None

# Initialize Firebase
try:
    initialize_firebase()
except Exception as e:
    print(f"Warning: Firebase initialization failed: {e}")
    print("Authentication endpoints will not work without Firebase credentials")

# Initialize modules
forecaster = AQIForecaster()
router     = RoutePlanner()

from backend.services.cost_calculator import CostCalculatorService
from backend.services.usage_tracking import UsageTrackingService
cost_calculator = CostCalculatorService()
usage_tracker = UsageTrackingService(limit=5)

advisor    = HealthAdvisor()
simulator  = PolicySimulator()

ECO_DRIVES = [
    {
        "id": 1,
        "title": "Pune River Cleanup Sprint",
        "category": "Cleanup",
        "description": "Collect and segregate waste from riverbanks and public trails to keep the city cleaner and reduce pollution.",
        "city": "Pune",
        "location": "Pune, Maharashtra",
        "date": "2026-04-12",
        "time": "7:00 AM - 10:00 AM",
        "volunteers": 42,
        "max_volunteers": 60,
        "status": "Open",
        "organizer": "EcoStride Team",
    },
    {
        "id": 2,
        "title": "Green Campus Revival",
        "category": "Tree Planting",
        "description": "Plant native trees and restore green cover across campus and neighborhood spaces.",
        "city": "Pune",
        "location": "Viman Nagar",
        "date": "2026-04-18",
        "time": "8:30 AM - 12:30 PM",
        "volunteers": 28,
        "max_volunteers": 50,
        "status": "Open",
        "organizer": "Urban Greens",
    },
    {
        "id": 3,
        "title": "Plastic-Free Market Walk",
        "category": "Awareness",
        "description": "Run a neighborhood awareness walk to promote refuse-free alternatives and better disposal habits.",
        "city": "Pune",
        "location": "FC Road",
        "date": "2026-04-24",
        "time": "6:30 PM - 8:00 PM",
        "volunteers": 17,
        "max_volunteers": 30,
        "status": "Limited",
        "organizer": "Community Action Group",
    },
]

# Start periodic AQI notification checks after application services initialize.
start_background_tasks()

# --- Page Routes ---
@app.route('/', methods=['GET'])
def index():
    return render_template('index.html')

@app.route('/forecast', methods=['GET'])
def forecast_page():
    return render_template('forecast.html')

@app.route('/routing', methods=['GET'])
def routing_page():
    return render_template('routing.html')

@app.route('/sources', methods=['GET'])
def sources_page():
    return render_template('sources.html')

@app.route('/health', methods=['GET'])
def health_page():
    return render_template('health.html')

@app.route('/policy', methods=['GET'])
def policy_page():
    return render_template('policy.html')


# --- Forecast API Endpoints ---
@app.route('/api/forecast/current', methods=['GET'])
def get_current_aqi():
    city = request.args.get('city', 'Pune')
    try:
        lat = float(request.args.get('lat')) if request.args.get('lat') else None
        lon = float(request.args.get('lon')) if request.args.get('lon') else None
    except:
        lat, lon = None, None

    # If no coordinates provided, geocode the city name so Compare works correctly
    if lat is None or lon is None:
        try:
            import requests as req
            geo = req.get(
                'https://nominatim.openstreetmap.org/search',
                params={'q': city, 'format': 'json', 'limit': 1},
                headers={'User-Agent': 'EcoStride/1.0'},
                timeout=6
            )
            geo_data = geo.json()
            if geo_data:
                lat = float(geo_data[0]['lat'])
                lon = float(geo_data[0]['lon'])
            else:
                lat, lon = 18.5204, 73.8567
        except:
            lat, lon = 18.5204, 73.8567

    current = forecaster.get_current(location=city, lat=lat, lon=lon)
    # Attach lat/lon so Compare.jsx can forward them to predict endpoint
    current['lat'] = lat
    current['lon'] = lon
    return jsonify({"status": "success", "data": current})

@app.route('/api/forecast/predict', methods=['POST'])
def predict_aqi():
    data = request.json or {}
    try:
        lat = float(data.get('lat')) if data.get('lat') is not None else 18.5204
        lon = float(data.get('lon')) if data.get('lon') is not None else 73.8567
    except:
        lat, lon = 18.5204, 73.8567
    city = data.get('city', 'Pune')
    predictions = forecaster.predict_72h(location=city, lat=lat, lon=lon)
    return jsonify({"status": "success", "data": predictions})

# --- Routing API Endpoints ---
@app.route('/api/route/calculate', methods=['POST'])
def calculate_route():
    data = request.json or {}
    start_name = data.get('start_name')
    end_name   = data.get('end_name')
    
    start_coords = None
    if 'start_lat' in data and 'start_lon' in data:
        start_coords = [float(data['start_lon']), float(data['start_lat'])]
        
    end_coords = None
    if 'end_lat' in data and 'end_lon' in data:
        end_coords = [float(data['end_lon']), float(data['end_lat'])]
        
    mode  = data.get('mode', 'driving')
    vehicle_type = data.get('vehicle_type', 'petrol_car')
    try:
        lat = float(data.get('lat')) if data.get('lat') else 18.5204
        lon = float(data.get('lon')) if data.get('lon') else 73.8567
    except:
        lat, lon = 18.5204, 73.8567
    city = data.get('city', 'Pune')
    
    # Check auth for usage limits
    auth_header = request.headers.get('Authorization')
    user_info = None
    if auth_header and auth_header.startswith('Bearer '):
        token = auth_header.split('Bearer ')[1]
        try:
            from firebase_admin import auth as fb_auth
            user_info = fb_auth.verify_id_token(token)
        except:
            pass
            
    if not start_name or not end_name:
        return jsonify({"status": "error", "message": "Start and end locations are required"}), 400
        
    try:
        routes = router.find_routes(start_name, end_name, city, lat, lon, mode, start_coords, end_coords)
        capture_observation_async(routes)
        try:
            from backend.services.community_issues import CommunityIssueService
            routes = CommunityIssueService().enrich_routes(routes)
        except Exception as community_error:
            # Community data is additive; do not make OSRM/AQI routing unavailable
            # when Firebase is temporarily unavailable.
            print(f"Community route enrichment unavailable: {community_error}")
        
        # New Feature: Cost Calculation and Usage Tracking
        advanced_analysis_blocked = False
        usage_remaining = 0
        
        can_proceed, remaining = usage_tracker.check_and_increment_usage(user_info)
        
        if can_proceed:
            routes = cost_calculator.compare_routes(routes, vehicle_type)
            usage_remaining = remaining
        else:
            advanced_analysis_blocked = True
            
        return jsonify({
            "status": "success", 
            "routes": routes,
            "advanced_analysis_blocked": advanced_analysis_blocked,
            "usage_remaining": usage_remaining
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"status": "error", "message": f"Routing calculation failed: {str(e)}"}), 500


@app.route('/api/green-impact/corridors', methods=['GET'])
def get_green_impact_corridors():
    """Return stored aggregated Green Impact corridor records."""
    try:
        from firebase_admin import db as rtdb

        data = rtdb.reference(SEGMENTS_PATH).get() or {}
        if not isinstance(data, dict):
            return jsonify({"status": "error", "message": "Invalid corridor data"}), 500

        corridors = [record for record in data.values() if isinstance(record, dict)]
        city_lat = request.args.get("lat", type=float)
        city_lon = request.args.get("lon", type=float)
        radius_meters = request.args.get(
            "radiusMeters",
            type=float,
        )
        if city_lat is not None and city_lon is not None:
            radius_meters = radius_meters or float(os.getenv("GREEN_IMPACT_CITY_RADIUS_METERS", "15000"))
            if radius_meters <= 0 or radius_meters > 100000:
                return jsonify({"status": "error", "message": "radiusMeters must be between 1 and 100000"}), 400

            def inside_city(record):
                coordinates = (record.get("geometry") or {}).get("coordinates", [])
                if not isinstance(coordinates, list) or not coordinates:
                    return False
                return all(
                    _distance_meters(city_lat, city_lon, coordinate[1], coordinate[0]) <= radius_meters
                    for coordinate in coordinates
                    if isinstance(coordinate, list) and len(coordinate) >= 2
                ) and all(
                    isinstance(coordinate, list) and len(coordinate) >= 2
                    for coordinate in coordinates
                )

            corridors = [record for record in corridors if inside_city(record)]
        corridors.sort(key=lambda record: record.get("updatedAt") or 0, reverse=True)
        last_updated = max(
            (record.get("updatedAt") for record in corridors if isinstance(record.get("updatedAt"), (int, float))),
            default=None,
        )
        stale_after_seconds = int(os.getenv("GREEN_IMPACT_STALE_AFTER_SECONDS", "86400"))
        stale = (
            last_updated is not None
            and (datetime.now(timezone.utc).timestamp() * 1000 - last_updated) > stale_after_seconds * 1000
        )
        return jsonify({
            "status": "success",
            "corridors": corridors,
            "lastUpdatedAt": last_updated,
            "stale": stale,
            "scope": {
                "latitude": city_lat,
                "longitude": city_lon,
                "radiusMeters": radius_meters if city_lat is not None and city_lon is not None else None,
            },
        }), 200
    except Exception as error:
        print(f"Green Impact corridor read failed: {type(error).__name__}")
        return jsonify({"status": "error", "message": "Green Impact data is unavailable"}), 503


def _distance_meters(first_lat, first_lon, second_lat, second_lon):
    earth_radius = 6371000
    lat_delta = math.radians(second_lat - first_lat)
    lon_delta = math.radians(second_lon - first_lon)
    first_lat_rad = math.radians(first_lat)
    second_lat_rad = math.radians(second_lat)
    haversine = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(first_lat_rad) * math.cos(second_lat_rad) * math.sin(lon_delta / 2) ** 2
    )
    return 2 * earth_radius * math.asin(math.sqrt(haversine))


@app.route('/api/green-impact/plantation-guidance', methods=['POST'])
def plantation_guidance():
    """Generate preliminary AI guidance for a selected modelled corridor."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "A JSON object is required"}), 400

    corridor = data.get("corridor")
    city = str(data.get("city") or "").strip()
    if not isinstance(corridor, dict) or not city:
        return jsonify({"status": "error", "message": "city and corridor are required"}), 400

    question = (
        f"For the selected modelled exposure corridor in {city}, provide preliminary planting guidance. "
        "Suggest suitable plant or tree categories only as candidates, and explain the air-quality or "
        "barrier rationale in practical terms. Do not infer soil, water availability, permissions, "
        "underground utilities, road safety, species survival, or quantified pollution reduction from "
        "the exposure score. State that local forestry, horticulture, and municipal experts must review "
        "the recommendation before planting. Clearly label this as modelled, preliminary guidance."
    )
    context = {
        "city": city,
        "corridor_id": corridor.get("segmentId"),
        "mean_modelled_exposure_score": corridor.get("meanExposureScore"),
        "observation_count": corridor.get("observationCount"),
        "evidence_status": corridor.get("evidenceStatus"),
        "source_type": corridor.get("sourceType"),
        "first_observed_at": corridor.get("firstObservedAt"),
        "last_observed_at": corridor.get("lastObservedAt"),
    }
    try:
        answer = advisor.answer_gemini_question(question, context)
        return jsonify({
            "status": "success",
            "guidance": answer,
            "label": "PRELIMINARY AI GUIDANCE — MODELLED EXPOSURE, NOT A PLANTING OR POLLUTION-REDUCTION GUARANTEE",
        }), 200
    except Exception as error:
        print(f"Plantation guidance failed: {type(error).__name__}")
        return jsonify({"status": "error", "message": "AI guidance is unavailable"}), 503


@app.route('/api/green-impact/plantation-plans', methods=['GET', 'POST'])
def plantation_plans():
    """Read or create reviewer-authored preliminary plantation plans."""
    identity = get_reviewer_identity()
    if identity is None:
        return jsonify({"status": "error", "message": "Reviewer authorization required"}), 403

    try:
        from firebase_admin import db as rtdb

        plans_ref = rtdb.reference(PLANTATION_PLANS_PATH)
        if request.method == 'GET':
            data = plans_ref.get() or {}
            plans = [plan for plan in data.values() if isinstance(plan, dict)]
            plans.sort(key=lambda plan: plan.get("createdAt", 0), reverse=True)
            return jsonify({"status": "success", "plans": plans}), 200

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"status": "error", "message": "A JSON object is required"}), 400

        species = payload.get("species")
        plan_status = payload.get("planStatus")
        notes = payload.get("siteSuitabilityNotes", "")
        quantity = payload.get("provisionalQuantity")
        corridor_id = payload.get("corridorId")

        if not isinstance(species, str) or not species.strip() or len(species.strip()) > 120:
            return jsonify({"status": "error", "message": "species is required and must be 120 characters or fewer"}), 400
        if not isinstance(plan_status, str) or not plan_status.strip() or len(plan_status.strip()) > 40:
            return jsonify({"status": "error", "message": "planStatus is required and must be 40 characters or fewer"}), 400
        if not isinstance(notes, str) or len(notes) > 2000:
            return jsonify({"status": "error", "message": "siteSuitabilityNotes must be 2000 characters or fewer"}), 400
        if quantity is not None and (
            isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0
        ):
            return jsonify({"status": "error", "message": "provisionalQuantity must be a non-negative integer"}), 400
        if corridor_id is not None and (
            not isinstance(corridor_id, str) or len(corridor_id) > 160
        ):
            return jsonify({"status": "error", "message": "corridorId must be a string"}), 400

        plan = {
            "species": species.strip(),
            "provisionalQuantity": quantity,
            "siteSuitabilityNotes": notes.strip(),
            "planStatus": plan_status.strip(),
            "corridorId": corridor_id.strip() if isinstance(corridor_id, str) else None,
            "sourceType": "preliminary_plantation_plan",
            "createdAt": int(datetime.now(timezone.utc).timestamp() * 1000),
            "reviewerUid": identity.get("uid"),
            "reviewerRole": identity.get("role", "admin") if identity.get("admin") is True else identity.get("role"),
        }
        plan_ref = plans_ref.push()
        plan_ref.set(plan)
        return jsonify({"status": "success", "plan": {"id": plan_ref.key, **plan}}), 201
    except Exception as error:
        print(f"Plantation plan operation failed: {type(error).__name__}")
        return jsonify({"status": "error", "message": "Plantation plan operation failed"}), 503


# --- Source Detection Endpoints (Now Dynamic) ---
@app.route('/api/source/detect', methods=['GET'])
def detect_sources():
    lat = float(request.args.get('lat', 18.5204))
    lon = float(request.args.get('lon', 73.8567))
    city = request.args.get('city', 'Pune')
    sources = simulator.detect_city_industries(lat, lon, city)
    return jsonify({"status": "success", "detected_sources": sources})

# --- Colony AQI Pins ---
@app.route('/api/map/pins', methods=['GET'])
def get_map_pins():
    """Returns live AQI data for dynamic map pins."""
    lat = float(request.args.get('lat', 18.5204))
    lon = float(request.args.get('lon', 73.8567))
    city = request.args.get('city', 'Pune')
    bounds = None
    bound_keys = ('south', 'west', 'north', 'east')
    if all(request.args.get(key) for key in bound_keys):
        try:
            bounds = {key: float(request.args.get(key)) for key in bound_keys}
        except (TypeError, ValueError):
            bounds = None
    pins = forecaster.get_colony_pins(lat, lon, city, bounds=bounds)
    return jsonify({"status": "success", "pins": pins})

@app.route('/api/places/search', methods=['GET'])
def search_places():
    query = request.args.get('q', '').strip()
    if len(query) < 3:
        return jsonify({"status": "success", "places": []})

    curated_places = [
        {
            'name': location['name'],
            'display': f"{location['name']}, Pune, Maharashtra",
            'lat': float(location['lat']),
            'lon': float(location['lon']),
            'source': 'ecostride_curated',
        }
        for location in find_pune_locations(query)
    ]

    try:
        import requests as req
        response = req.get(
            'https://nominatim.openstreetmap.org/search',
            params={
                'q': f'{query}, India',
                'format': 'jsonv2',
                'limit': 6,
                'addressdetails': 1,
            },
            headers={'User-Agent': 'EcoStride/1.0 (place-search)'},
            timeout=5,
        )
        response.raise_for_status()
        places = list(curated_places)
        seen = {(round(place['lat'], 5), round(place['lon'], 5)) for place in places}
        for item in response.json():
            place = {
                'name': item.get('display_name', '').split(',')[0],
                'display': item.get('display_name', ''),
                'lat': float(item['lat']),
                'lon': float(item['lon']),
                'source': 'nominatim',
            }
            coordinate_key = (round(place['lat'], 5), round(place['lon'], 5))
            if coordinate_key not in seen:
                places.append(place)
                seen.add(coordinate_key)
        return jsonify({"status": "success", "places": places})
    except (ValueError, TypeError, req.RequestException) as error:
        print(f"Place search error: {error}")
        return jsonify({"status": "success", "places": curated_places})

# --- Health Advisory Endpoints ---
@app.route('/api/health/advisory', methods=['POST'])
def get_advisory():
    data    = request.json or {}
    profile = data.get('profile', {})
    lat = float(profile.get('lat', 18.5204))
    lon = float(profile.get('lon', 73.8567))
    location = profile.get('location', 'Pune')

    current   = forecaster.get_current(location=location, lat=lat, lon=lon)
    aqi_value = current.get('aqi', 100)

    risk   = advisor.calculate_risk_score(aqi_value, profile)
    advice = advisor.generate_advisory(profile, aqi_value)

    return jsonify({
        "status":          "success",
        "current_aqi":     aqi_value,
        "aqi_category":    current.get("category", ""),
        "pollutants":      {k: current.get(k) for k in ["pm2_5", "pm10", "no2", "o3", "so2", "co"]},
        "risk_assessment": risk,
        "advisory":        advice,
    })

@app.route('/api/health/chat', methods=['POST'])
def health_chat():
    data = request.json or {}
    question = str(data.get('message', '')).strip()
    if not question:
        return jsonify({"status": "error", "message": "A question is required"}), 400

    profile = data.get('profile', {})
    city = profile.get('location', 'Pune')
    try:
        lat = float(profile.get('lat', 18.5204))
        lon = float(profile.get('lon', 73.8567))
    except (TypeError, ValueError):
        lat, lon = 18.5204, 73.8567

    current = forecaster.get_current(location=city, lat=lat, lon=lon)
    context = {
        "city": city,
        "latitude": lat,
        "longitude": lon,
        "aqi": current.get('aqi'),
        "category": current.get('category'),
        "pollutants": {key: current.get(key) for key in ('pm2_5', 'pm10', 'no2', 'o3', 'so2', 'co')},
        "age": profile.get('age'),
        "conditions": profile.get('conditions', 'None reported'),
        "activity": profile.get('activity', 'Moderate'),
        "allergies": profile.get('allergies', ''),
    }
    answer = advisor.answer_gemini_question(question, context, data.get('history', []))
    return jsonify({"status": "success", "answer": answer, "context": context})

@app.route('/api/chat', methods=['POST'])
def chat():
    data = request.json or {}
    question = str(data.get('message', '')).strip()
    if not question:
        return jsonify({"status": "error", "message": "A question is required"}), 400

    city = str(data.get('city') or 'Pune')
    try:
        lat = float(data.get('lat')) if data.get('lat') is not None else 18.5204
        lon = float(data.get('lon')) if data.get('lon') is not None else 73.8567
    except (TypeError, ValueError):
        lat, lon = 18.5204, 73.8567

    current = forecaster.get_current(location=city, lat=lat, lon=lon)
    context = {
        "city": city,
        "latitude": lat,
        "longitude": lon,
        "aqi": current.get('aqi'),
        "category": current.get('category'),
        "pollutants": {key: current.get(key) for key in ('pm2_5', 'pm10', 'no2', 'o3', 'so2', 'co')},
    }
    answer = advisor.answer_chat_question(question, context)
    return jsonify({"status": "success", "answer": answer, "context": context})

# --- Policy Simulation Endpoints ---
@app.route('/api/policy/scenarios', methods=['GET'])
def get_scenarios():
    lat = float(request.args.get('lat', 18.5204))
    lon = float(request.args.get('lon', 73.8567))
    city = request.args.get('city', 'Pune')
    scenarios = simulator.generate_policies_for_city(lat, lon, city)
    return jsonify({"status": "success", "scenarios": scenarios})

@app.route('/api/policy/simulate', methods=['POST'])
def simulate_policy():
    data             = request.json or {}
    selected_policies = data.get('policies', [])
    lat = float(data.get('lat', 18.5204))
    lon = float(data.get('lon', 73.8567))
    city = data.get('city', 'Pune')

    # Live current data as the simulation baseline
    current_state        = forecaster.get_current(location=city, lat=lat, lon=lon)
    simulation_result    = simulator.simulate_policy(current_state, selected_policies, city)

    return jsonify({"status": "success", "impact": simulation_result, "baseline_aqi": current_state.get("aqi")})


# --- Alert System Endpoints ---
@app.route('/api/alerts/subscribe', methods=['POST'])
def subscribe_alerts():
    try:
        from backend.services.alert_service import AQIAlertService
    except ImportError:
        from services.alert_service import AQIAlertService
    svc = AQIAlertService()
    data = request.json or {}
    contact = (data.get('contact') or '').strip()
    if not contact:
        return jsonify({"status": "error", "message": "Email address or contact is required."}), 400

    city = (data.get('city') or 'Pune').strip()
    try:
        lat = float(data.get('lat', 18.5204))
    except (ValueError, TypeError):
        lat = 18.5204
    try:
        lon = float(data.get('lon', 73.8567))
    except (ValueError, TypeError):
        lon = 73.8567
    try:
        threshold = int(data.get('threshold', 100))
    except (ValueError, TypeError):
        threshold = 100

    contact_type = 'email' if '@' in contact else 'sms'
    try:
        result = svc.subscribe(contact, contact_type, city, lat, lon, threshold)
        return jsonify({
            "status": "success",
            "message": f"You'll receive alerts when AQI exceeds {threshold}",
            **result
        })
    except Exception as e:
        print(f"Error subscribing alerts: {e}")
        return jsonify({"status": "error", "message": str(e)}), 400

@app.route('/api/alerts/unsubscribe', methods=['POST'])  
def unsubscribe_alerts():
    try:
        from backend.services.alert_service import AQIAlertService
    except ImportError:
        from services.alert_service import AQIAlertService
    svc = AQIAlertService()
    data = request.json or {}
    contact = data.get('contact')
    try:
        svc.unsubscribe(contact)
        return jsonify({"status": "success"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400

@app.route('/api/alerts/status', methods=['GET'])
def get_alert_status():
    contact = request.args.get('contact', '').strip()
    if not contact:
        return jsonify({"status": "error", "message": "contact parameter required"}), 400
    try:
        from backend.services.alert_service import AQIAlertService
    except ImportError:
        from services.alert_service import AQIAlertService
    svc = AQIAlertService()
    sub = svc.get_subscription(contact)
    return jsonify({"status": "success", "subscription": sub})


@app.route('/api/alerts/test', methods=['POST'])
def test_alert():
    from backend.services.alert_service import AQIAlertService
    svc = AQIAlertService()
    data = request.json or {}
    contact = data.get('contact')
    if not contact:
        return jsonify({"status": "error", "message": "contact is required"}), 400
    contact_type = 'email' if '@' in contact else 'sms'
    city = data.get('city', 'Amravati')
    try:
        if contact_type == 'email':
            svc.send_email_alert(contact, city, 150, "Test Alert")
        else:
            svc.send_sms_alert(contact, city, 150, "Test Alert")
        return jsonify({"status": "success", "message": "Test sent"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/community/report', methods=['POST'])
def community_report():
    from backend.services.community_issues import CommunityIssueService
    user = get_authenticated_user()
    if not user:
        return jsonify({"status": "error", "message": "Authentication is required"}), 401
    data = request.json or {}
    success, result = CommunityIssueService().create_report(data, user)
    if not success:
        return jsonify({"status": "error", **result}), 400

    return jsonify({
        "status": "success",
        **result,
        "message": "Report submitted successfully",
    }), 201


@app.route('/api/community/reports', methods=['GET'])
def get_community_reports():
    """Fetch community reports for the public community page"""
    try:
        from backend.services.community_issues import CommunityIssueService
        filters = {key: request.args.get(key) for key in ("city", "lat", "lon", "radius", "status") if request.args.get(key)}
        reports = CommunityIssueService().get_reports(filters)
        return jsonify({"status": "success", "reports": reports}), 200
    except Exception as e:
        print(f"Error fetching community reports: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/community/reports/<report_id>/feedback', methods=['POST'])
def community_report_feedback(report_id):
    from backend.services.community_issues import CommunityIssueService
    user = get_authenticated_user()
    if not user:
        return jsonify({"status": "error", "message": "Authentication is required"}), 401
    try:
        success, result = CommunityIssueService().submit_feedback(report_id, request.json or {}, user)
        return jsonify({"status": "success" if success else "error", **result}), 200 if success else 400
    except Exception as exc:
        print(f"Error submitting community feedback: {exc}")
        return jsonify({"status": "error", "message": "Unable to submit feedback"}), 500


# ─── PDF Download Endpoints ───────────────────────────────────────────────────
@app.route('/api/pdf/forecast', methods=['POST'])
def download_forecast_pdf():
    """Generate a PDF for the 72h AQI forecast and return it as a file download."""
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    data = request.json or {}
    city = data.get('city', 'Unknown')
    predictions = data.get('predictions', [])

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    elements = []

    # Title
    title = Paragraph(f"<font color='#8B5CF6' size=18><b>EcoStride – 72h AQI Forecast: {city}</b></font>", styles['Normal'])
    elements.append(title)
    elements.append(Spacer(1, 12))

    generated = Paragraph(f"<font size=9 color='grey'>Generated on: {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')}</font>", styles['Normal'])
    elements.append(generated)
    elements.append(Spacer(1, 18))

    # Table
    table_data = [["Time", "AQI", "Category"]]
    for p in predictions:
        table_data.append([p.get('timestamp', ''), str(p.get('aqi', '')), p.get('category', '')])

    t = Table(table_data, colWidths=[200, 80, 200])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#8B5CF6')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 11),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#F5F0FF'), colors.white]),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('ALIGN', (1, 1), (1, -1), 'CENTER'),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 16))

    footer = Paragraph("<font size=8 color='grey'>ECOSTRIDE: Environmental Health & Safe Routing Platform</font>", styles['Normal'])
    elements.append(footer)

    doc.build(elements)
    buffer.seek(0)
    return send_file(
        buffer,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f'EcoStride_Forecast_{city}.pdf'
    )


@app.route('/api/pdf/compare', methods=['POST'])
def download_compare_pdf():
    """Generate a comparison PDF for two cities."""
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    data = request.json or {}
    city1 = data.get('city1', 'City 1')
    city2 = data.get('city2', 'City 2')
    d1 = data.get('data1', {})
    d2 = data.get('data2', {})

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    elements = []

    title = Paragraph(f"<font color='#00D4FF' size=18><b>EcoStride – City AQI Comparison</b></font>", styles['Normal'])
    elements.append(title)
    elements.append(Spacer(1, 12))

    generated = Paragraph(f"<font size=9 color='grey'>Generated on: {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')}</font>", styles['Normal'])
    elements.append(generated)
    elements.append(Spacer(1, 18))

    metrics = ['AQI', 'Category', 'PM2.5', 'PM10', 'NO2']
    keys    = ['aqi', 'category', 'pm2_5', 'pm10', 'no2']
    table_data = [["Metric", city1, city2]]
    for metric, key in zip(metrics, keys):
        table_data.append([metric, str(d1.get(key, 'N/A')), str(d2.get(key, 'N/A'))])

    t = Table(table_data, colWidths=[160, 160, 160])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#00D4FF')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 11),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#F0FEFF'), colors.white]),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 16))

    footer = Paragraph("<font size=8 color='grey'>ECOSTRIDE: Environmental Health & Safe Routing Platform</font>", styles['Normal'])
    elements.append(footer)

    doc.build(elements)
    buffer.seek(0)
    return send_file(
        buffer,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f'EcoStride_Compare_{city1}_vs_{city2}.pdf'
    )


# --- Authentication & Onboarding Endpoints ---
@app.route('/api/auth/signin', methods=['POST'])
def signin_with_google():
    """
    Verify Google ID token and sign in user
    Expected JSON: { "idToken": "..." }
    """
    try:
        data = request.json or {}
        id_token = data.get('idToken')
        
        if not id_token:
            return jsonify({"status": "error", "message": "idToken is required"}), 400
        
        # Verify token with Firebase
        user_info = verify_google_token(id_token)
        if not user_info:
            return jsonify({"status": "error", "message": "Invalid or expired token"}), 401
        
        uid = user_info['uid']
        email = user_info['email']
        name = user_info['name']
        
        # Check if user exists
        if not user_exists(uid):
            # Create new user
            success, message = create_user(uid, email, name)
            if not success:
                return jsonify({"status": "error", "message": message}), 400
            
            return jsonify({
                "status": "success",
                "message": "User created",
                "user": {
                    "uid": uid,
                    "email": email,
                    "name": name,
                    "isNewUser": True
                }
            }), 201
        else:
            # User exists, return user data
            user_data = get_user_data(uid)
            return jsonify({
                "status": "success",
                "message": "User logged in",
                "user": {
                    "uid": uid,
                    "email": email,
                    "name": name,
                    **user_data
                },
                "isNewUser": False
            }), 200
    
    except Exception as e:
        print(f"Sign-in error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/auth/profile', methods=['GET'])
def get_profile():
    """
    Get user profile data
    Required header: Authorization: Bearer <idToken>
    """
    try:
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return jsonify({"status": "error", "message": "No valid authorization token"}), 401
        
        id_token = auth_header[7:]  # Remove 'Bearer '
        user_info = verify_google_token(id_token)
        
        if not user_info:
            return jsonify({"status": "error", "message": "Invalid token"}), 401
        
        uid = user_info['uid']
        user_data = get_user_data(uid)
        
        if not user_data:
            return jsonify({"status": "error", "message": "User not found"}), 404
        
        return jsonify({
            "status": "success",
            "user": {
                "uid": uid,
                **user_data
            }
        }), 200
    
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/auth/profile', methods=['POST'])
def update_profile():
    """
    Update user profile with onboarding data
    Required header: Authorization: Bearer <idToken>
    Expected JSON: {
        "name": "...",
        "dob": "YYYY-MM-DD",
        "age": 25,
        "medical_conditions": ["Asthma", "..."],
        "activity_level": "Moderate",
        "emergency_contact": "...",
        "allergies": "..."
    }
    """
    try:
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return jsonify({"status": "error", "message": "No valid authorization token"}), 401
        
        id_token = auth_header[7:]
        user_info = verify_google_token(id_token)
        
        if not user_info:
            return jsonify({"status": "error", "message": "Invalid token"}), 401
        
        uid = user_info['uid']
        data = request.json or {}
        
        # Prepare profile data
        profile_data = {
            'dob': data.get('dob'),
            'age': data.get('age'),
            'medical_conditions': data.get('medical_conditions', []),
            'activity_level': data.get('activity_level'),
            'profile_completed': True
        }
        
        # Optional fields
        if data.get('emergency_contact'):
            profile_data['emergency_contact'] = data.get('emergency_contact')
        
        if data.get('allergies'):
            profile_data['allergies'] = data.get('allergies')
        
        # Update name if provided
        if data.get('name'):
            profile_data['name'] = data.get('name')
        
        success, message = update_user_profile(uid, profile_data)
        
        if not success:
            return jsonify({"status": "error", "message": message}), 400
        
        return jsonify({
            "status": "success",
            "message": "Profile updated",
            "user": {
                "uid": uid,
                **profile_data
            }
        }), 200
    
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/auth/check-email', methods=['POST'])
def check_email():
    """
    Check if email is already registered
    Expected JSON: { "email": "..." }
    """
    try:
        data = request.json or {}
        email = data.get('email')
        
        if not email:
            return jsonify({"status": "error", "message": "email is required"}), 400
        
        uid = get_user_by_email(email)
        exists = uid is not None
        
        return jsonify({
            "status": "success",
            "exists": exists
        }), 200
    
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/auth/verify', methods=['POST'])
def verify_token():
    """
    Verify if a Firebase Google ID token is valid.
    Expected JSON: { "idToken": "..." }
    """
    try:
        data = request.json or {}
        id_token = data.get('idToken')

        if not id_token:
            return jsonify({
                "status": "error",
                "message": "idToken is required"
            }), 400

        # Verify token using Firebase Admin SDK
        user_info = verify_google_token(id_token)

        if not user_info:
            return jsonify({
                "status": "valid",
                "valid": False,
                "message": "Invalid or expired token"
            }), 401

        # Token is valid
        return jsonify({
            "status": "valid",
            "valid": True,
            "user": user_info
        }), 200

    except Exception as e:
        # Log error for debugging
        print("Error verifying token:", e)
        return jsonify({
            "status": "error",
            "message": "Internal server error"
        }), 500
# ─── Admin API Endpoints ──────────────────────────────────────────────────────

@app.route('/api/admin/users', methods=['GET'])
def admin_list_users():
    """
    Return all users from Firebase Realtime DB.
    """
    try:
        from firebase_admin import db as rtdb
        users_ref = rtdb.reference('users')
        users_data = users_ref.get()

        if not users_data:
            return jsonify({"status": "success", "users": []}), 200

        users_list = []
        for uid, data in users_data.items():
            if data:
                users_list.append({
                    "uid":       uid,
                    "name":      data.get("name", ""),
                    "email":     data.get("email", ""),
                    "createdAt": data.get("created_at", ""),
                    "status":    data.get("status", "active"),
                })

        return jsonify({"status": "success", "users": users_list}), 200
    except Exception as e:
        print(f"Admin list users error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/users/<uid>/block', methods=['POST'])
def admin_block_user(uid):
    """Set user status to 'blocked' in Realtime DB."""
    try:
        from firebase_admin import db as rtdb
        user_ref = rtdb.reference(f'users/{uid}')
        if user_ref.get() is None:
            return jsonify({"status": "error", "message": "User not found"}), 404
        user_ref.update({"status": "blocked"})
        return jsonify({"status": "success", "message": "User blocked"}), 200
    except Exception as e:
        print(f"Admin block user error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/users/<uid>/unblock', methods=['POST'])
def admin_unblock_user(uid):
    """Set user status back to 'active' in Realtime DB."""
    try:
        from firebase_admin import db as rtdb
        user_ref = rtdb.reference(f'users/{uid}')
        if user_ref.get() is None:
            return jsonify({"status": "error", "message": "User not found"}), 404
        user_ref.update({"status": "active"})
        return jsonify({"status": "success", "message": "User unblocked"}), 200
    except Exception as e:
        print(f"Admin unblock user error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/users/<uid>', methods=['DELETE'])
def admin_delete_user(uid):
    """
    Delete a user:
    1. Remove from Firebase Auth
    2. Remove from Realtime DB users/
    3. Add email to blacklist/
    """
    try:
        from firebase_admin import auth as fbauth, db as rtdb
        from datetime import datetime

        # Get user data before deletion for blacklist
        user_ref = rtdb.reference(f'users/{uid}')
        user_data = user_ref.get()

        if not user_data:
            return jsonify({"status": "error", "message": "User not found"}), 404

        email = user_data.get("email", "")

        # 1. Delete from Firebase Auth (best-effort)
        try:
            fbauth.delete_user(uid)
        except Exception as auth_err:
            print(f"Firebase Auth delete error (continuing): {auth_err}")

        # 2. Remove from Realtime DB
        user_ref.delete()

        # 3. Blacklist the email
        if email:
            blacklist_ref = rtdb.reference('blacklist')
            blacklist_ref.push({
                "email":     email,
                "blockedAt": datetime.now().isoformat(),
            })

        return jsonify({
            "status":  "success",
            "message": f"User {uid} deleted and email blacklisted."
        }), 200

    except Exception as e:
        print(f"Admin delete user error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


# ─── Emergency Broadcast Email API Endpoints ──────────────────────────────────

@app.route('/api/admin/broadcast/preview', methods=['POST'])
def preview_broadcast_email():
    """
    Generate a preview of the broadcast email with HTML rendering.
    Expected JSON: {
        "title": "Emergency Alert",
        "message": "System maintenance..."
    }
    """
    try:
        from backend.services.broadcast_email import EmergencyBroadcastService
        
        data = request.json or {}
        title = data.get('title', '')
        message = data.get('message', '')
        
        if not title or not message:
            return jsonify({
                "status": "error",
                "message": "title and message are required"
            }), 400
        
        service = EmergencyBroadcastService()
        html_preview = service.create_email_html(title, message)
        
        return jsonify({
            "status": "success",
            "preview": html_preview
        }), 200
    
    except ValueError as e:
        # SMTP credentials not configured
        return jsonify({
            "status": "error",
            "message": f"Broadcast email not configured: {str(e)}"
        }), 500
    except Exception as e:
        print(f"Preview broadcast email error: {e}")
        return jsonify({
            "status": "error",
            "message": str(e)
        }), 500


@app.route('/api/admin/broadcast/send', methods=['POST'])
def send_broadcast_email():
    """
    Send emergency broadcast email to all registered users.
    Expected JSON: {
        "title": "Emergency Alert",
        "message": "System maintenance scheduled...",
        "cc_emails": ["optional@email.com"],  // optional
        "bcc_emails": ["optional@email.com"]  // optional
    }
    """
    try:
        from backend.services.broadcast_email import EmergencyBroadcastService
        
        data = request.json or {}
        title = data.get('title', '')
        message = data.get('message', '')
        cc_emails = data.get('cc_emails', [])
        bcc_emails = data.get('bcc_emails', [])
        
        if not title or not message:
            return jsonify({
                "status": "error",
                "message": "title and message are required"
            }), 400
        
        # Validate email lists
        cc_emails = cc_emails if isinstance(cc_emails, list) else []
        bcc_emails = bcc_emails if isinstance(bcc_emails, list) else []
        
        service = EmergencyBroadcastService()
        success, stats = service.send_broadcast_email(
            title=title,
            message=message,
            cc_emails=cc_emails,
            bcc_emails=bcc_emails
        )
        
        response = {
            "status": "success" if success else "partial",
            "stats": {
                "total": stats.get('total', 0),
                "sent": stats.get('sent', 0),
                "failed": stats.get('failed', 0)
            }
        }
        
        # Include errors if any
        if stats.get('errors'):
            response['errors'] = stats['errors'][:10]  # Limit to first 10 errors
            response['error_count'] = len(stats.get('errors', []))
        
        http_status = 200 if success else (206 if stats.get('sent', 0) > 0 else 500)
        return jsonify(response), http_status
    
    except ValueError as e:
        # SMTP credentials not configured
        return jsonify({
            "status": "error",
            "message": f"Broadcast email not configured: {str(e)}"
        }), 500
    except Exception as e:
        print(f"Send broadcast email error: {e}")
        return jsonify({
            "status": "error",
            "message": str(e)
        }), 500


@app.route('/api/admin/broadcast/test', methods=['POST'])
def test_broadcast_email():
    """
    Send a test broadcast email to a specific address.
    Expected JSON: {
        "test_email": "test@example.com",
        "title": "Test Email",
        "message": "This is a test message"
    }
    """
    try:
        from backend.services.broadcast_email import EmergencyBroadcastService
        
        data = request.json or {}
        test_email = data.get('test_email', '')
        title = data.get('title', 'Test Email')
        message = data.get('message', 'This is a test broadcast email.')
        
        if not test_email:
            return jsonify({
                "status": "error",
                "message": "test_email is required"
            }), 400
        
        service = EmergencyBroadcastService()
        success, stats = service.send_bulk_email(
            recipient_emails=[test_email],
            title=title,
            message=message
        )
        
        return jsonify({
            "status": "success" if success else "error",
            "message": "Test email sent successfully" if success else "Failed to send test email",
            "sent": stats.get('sent', 0),
            "failed": stats.get('failed', 0),
            "errors": stats.get('errors', [])
        }), (200 if success else 500)
    
    except ValueError as e:
        return jsonify({
            "status": "error",
            "message": f"Broadcast email not configured: {str(e)}"
        }), 500
    except Exception as e:
        print(f"Test broadcast email error: {e}")
        return jsonify({
            "status": "error",
            "message": str(e)}
        ), 500


# ─── Community Message API Endpoints ────────────────────────────────────────

@app.route('/api/community/messages', methods=['GET'])
def get_community_messages():
    """Fetch all active (non-expired) community messages"""
    try:
        from backend.services.community_message import CommunityMessageService
        service = CommunityMessageService()
        messages = service.get_active_messages()
        return jsonify({"status": "success", "messages": messages}), 200
    except Exception as e:
        print(f"Error fetching community messages: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/community/message', methods=['POST'])
def create_public_community_message():
    """Create and publish a community message from the public community page"""
    try:
        from backend.services.community_message import CommunityMessageService

        data = request.json or {}
        title = data.get('title', '')
        content = data.get('content', '')
        expires_at = data.get('expiresAt', '')

        if not title or not content or not expires_at:
            return jsonify({"status": "error", "message": "title, content, and expiresAt are required"}), 400

        service = CommunityMessageService()
        success, result = service.create_message(title, content, expires_at)

        if success:
            return jsonify({"status": "success", **result}), 201
        return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error creating community message: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/community/message', methods=['POST'])
def create_community_message():
    """Create and publish a new community message (admin only)"""
    try:
        from backend.services.community_message import CommunityMessageService
        
        data = request.json or {}
        title = data.get('title', '')
        content = data.get('content', '')
        expires_at = data.get('expiresAt', '')
        
        if not title or not content or not expires_at:
            return jsonify({"status": "error", "message": "title, content, and expiresAt are required"}), 400
        
        service = CommunityMessageService()
        success, result = service.create_message(title, content, expires_at)
        
        if success:
            return jsonify({"status": "success", **result}), 201
        else:
            return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error creating community message: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/community/message/<message_id>', methods=['PUT'])
def update_community_message(message_id):
    """Update an existing community message (admin only)"""
    try:
        from backend.services.community_message import CommunityMessageService
        
        data = request.json or {}
        title = data.get('title', '')
        content = data.get('content', '')
        expires_at = data.get('expiresAt', '')
        
        if not title or not content or not expires_at:
            return jsonify({"status": "error", "message": "title, content, and expiresAt are required"}), 400
        
        service = CommunityMessageService()
        success, result = service.update_message(message_id, title, content, expires_at)
        
        if success:
            return jsonify({"status": "success", **result}), 200
        else:
            return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error updating community message: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/community/message/<message_id>', methods=['DELETE'])
def delete_community_message(message_id):
    """Delete a community message (admin only)"""
    try:
        from backend.services.community_message import CommunityMessageService
        service = CommunityMessageService()
        success, result = service.delete_message(message_id)
        
        if success:
            return jsonify({"status": "success", **result}), 200
        else:
            return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error deleting community message: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


# ─── Reports Management API Endpoints ───────────────────────────────────────

@app.route('/api/admin/reports', methods=['GET'])
def get_admin_reports():
    """Fetch all reports with optional filtering (admin only)"""
    try:
        from backend.services.reports_management import ReportsManagementService
        
        # Optional filter by status: 'resolved', 'unresolved', or None for all
        status_filter = request.args.get('status', None)
        
        service = ReportsManagementService()
        reports = service.get_all_reports(filter_status=status_filter)
        
        return jsonify({"status": "success", "reports": reports}), 200
    except Exception as e:
        print(f"Error fetching reports: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/reports/stats', methods=['GET'])
def get_reports_stats():
    """Get statistics about all reports (admin only)"""
    try:
        from backend.services.reports_management import ReportsManagementService
        
        service = ReportsManagementService()
        stats = service.get_report_stats()
        
        return jsonify({"status": "success", "stats": stats}), 200
    except Exception as e:
        print(f"Error getting report stats: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/reports/<report_id>/resolve', methods=['POST'])
def resolve_report(report_id):
    """Mark a report as resolved (admin only)"""
    try:
        from backend.services.reports_management import ReportsManagementService
        
        service = ReportsManagementService()
        success, result = service.mark_resolved(report_id)
        
        if success:
            return jsonify({"status": "success", **result}), 200
        else:
            return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error resolving report: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/reports/<report_id>/unresolve', methods=['POST'])
def unresolve_report(report_id):
    """Mark a report as unresolved (admin only)"""
    try:
        from backend.services.reports_management import ReportsManagementService
        
        service = ReportsManagementService()
        success, result = service.mark_unresolved(report_id)
        
        if success:
            return jsonify({"status": "success", **result}), 200
        else:
            return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error unresolving report: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/reports/<report_id>/comment', methods=['POST'])
def add_report_comment(report_id):
    """Add an admin comment to a report (admin only)"""
    try:
        from backend.services.reports_management import ReportsManagementService
        
        data = request.json or {}
        admin_email = data.get('adminEmail', '')
        comment = data.get('comment', '')
        
        if not admin_email or not comment:
            return jsonify({"status": "error", "message": "adminEmail and comment are required"}), 400
        
        service = ReportsManagementService()
        success, result = service.add_admin_comment(report_id, admin_email, comment)
        
        if success:
            return jsonify({"status": "success", **result}), 201
        else:
            return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error adding comment: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/reports/<report_id>', methods=['DELETE'])
def delete_admin_report(report_id):
    """Delete a report (admin only)"""
    try:
        from backend.services.reports_management import ReportsManagementService
        
        service = ReportsManagementService()
        success, result = service.delete_report(report_id)
        
        if success:
            return jsonify({"status": "success", **result}), 200
        else:
            return jsonify({"status": "error", **result}), 500
    except Exception as e:
        print(f"Error deleting report: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

# --- Admin Login Endpoint ---
@app.route('/api/auth/admin-login', methods=['POST'])
def admin_login():
    try:
        from firebase_admin import db as rtdb

        data = request.json or {}

        username = data.get('username', '').strip()
        password = data.get('password', '')

        if not username or not password:
            return jsonify({
                "status": "error",
                "message": "Username and password are required"
            }), 400

        # Try /admin first
        admins = rtdb.reference('admin').get()

        # Fallback to /admins
        if not admins:
            admins = rtdb.reference('admins').get()

        if not admins:
            return jsonify({
                "status": "error",
                "message": "No admin accounts found"
            }), 401

        # Expected Firebase structure:
        # admin/
        #   someKey/
        #     username: "admin"
        #     password: "..."
        if isinstance(admins, dict):
            admin_list = admins.values()
        else:
            admin_list = []

        matched_admin = next(
            (
                admin for admin in admin_list
                if isinstance(admin, dict)
                and admin.get('username') == username
                and admin.get('password') == password
            ),
            None
        )

        if not matched_admin:
            return jsonify({
                "status": "error",
                "message": "Invalid admin credentials"
            }), 401

        return jsonify({
            "status": "success",
            "message": "Admin login successful",
            "admin": {
                "username": matched_admin.get('username')
            }
        }), 200

    except Exception as e:
        print(f"Admin login error: {e}")
        return jsonify({
            "status": "error",
            "message": str(e)
        }), 500


# --- Eco Drives APIs ---
from backend.services.eco_drives import EcoDrivesService

eco_drives_service = EcoDrivesService()

def require_auth(f):
    from functools import wraps
    from flask import request, jsonify
    from backend.auth import verify_google_token
    
    @wraps(f)
    def decorated_function(*args, **kwargs):
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return jsonify({'status': 'error', 'message': 'No valid authorization token'}), 401
            
        id_token = auth_header[7:]
        user_info = verify_google_token(id_token)
        if not user_info:
            return jsonify({'status': 'error', 'message': 'Invalid token'}), 401
            
        return f(user_info, *args, **kwargs)
    return decorated_function

def require_organizer(f):
    from functools import wraps
    from flask import request, jsonify
    
    @wraps(f)
    @require_auth
    def decorated_function(user_info, *args, **kwargs):
        organizer = eco_drives_service.get_organizer(user_info['uid'])
        if not organizer or organizer.get('status') != 'approved':
            return jsonify({'status': 'error', 'message': 'Unauthorized organizer'}), 403
            
        return f(organizer, *args, **kwargs)
    return decorated_function


# Public Event APIs
@app.route('/api/events', methods=['GET'])
def get_events():
    status_filter = request.args.get('status')
    city = request.args.get('city')
    event_type = request.args.get('type')
    
    success, result = eco_drives_service.get_all_events(status_filter, city, event_type)
    if success:
        return jsonify({'status': 'success', 'events': result})
    return jsonify({'status': 'error', 'message': result}), 500

@app.route('/api/events/<event_id>', methods=['GET'])
def get_event_details(event_id):
    success, result = eco_drives_service.get_event(event_id)
    if success:
        return jsonify({'status': 'success', 'event': result})
    return jsonify({'status': 'error', 'message': result}), 404

@app.route('/api/events/<event_id>/join', methods=['POST'])
@require_auth
def request_to_join(user_info, event_id):
    success, result = eco_drives_service.request_to_join(event_id, user_info)
    if success:
        return jsonify({'status': 'success', 'message': result})
    return jsonify({'status': 'error', 'message': result}), 400

@app.route('/api/events/<event_id>/join-status', methods=['GET'])
@require_auth
def get_join_status(user_info, event_id):
    success, result = eco_drives_service.get_join_status(event_id, user_info['uid'])
    if success:
        return jsonify({'status': 'success', **result})
    return jsonify({'status': 'error', 'message': result}), 400

@app.route('/api/events/<event_id>/join', methods=['DELETE'])
@require_auth
def cancel_join_request(user_info, event_id):
    success, result = eco_drives_service.cancel_join_request(event_id, user_info['uid'])
    if success:
        return jsonify({'status': 'success', 'message': result})
    return jsonify({'status': 'error', 'message': result}), 400

# Organizer APIs
@app.route('/api/organizer/apply', methods=['POST'])
@require_auth
def apply_organizer(user_info):
    data = request.json or {}
    success, result = eco_drives_service.apply_organizer(user_info, data)
    if success:
        return jsonify({'status': 'success', 'organizer': result})
    return jsonify({'status': 'error', 'message': result}), 400

@app.route('/api/organizer/events', methods=['POST'])
@require_organizer
def create_org_event(organizer):
    data = request.json or {}
    success, result = eco_drives_service.create_event(organizer, data)
    if success:
        return jsonify({'status': 'success', 'event': result})
    return jsonify({'status': 'error', 'message': result}), 400

@app.route('/api/organizer/events', methods=['GET'])
@require_organizer
def get_org_events(organizer):
    success, result = eco_drives_service.get_organizer_events(organizer['uid'])
    if success:
        return jsonify({'status': 'success', 'events': result})
    return jsonify({'status': 'error', 'message': result}), 500

@app.route('/api/organizer/events/<event_id>', methods=['GET'])
@require_organizer
def get_org_event(organizer, event_id):
    success, result = eco_drives_service.get_event(event_id)
    if success and result.get('organizerId') == organizer['uid']:
        return jsonify({'status': 'success', 'event': result})
    return jsonify({'status': 'error', 'message': 'Not found or unauthorized'}), 404

@app.route('/api/organizer/events/<event_id>', methods=['PUT'])
@require_organizer
def update_org_event(organizer, event_id):
    data = request.json or {}
    success, result = eco_drives_service.update_event(organizer['uid'], event_id, data)
    if success:
        return jsonify({'status': 'success', 'message': result})
    return jsonify({'status': 'error', 'message': result}), 400

@app.route('/api/organizer/events/<event_id>/cancel', methods=['POST'])
@require_organizer
def cancel_org_event(organizer, event_id):
    success, result = eco_drives_service.cancel_event(organizer['uid'], event_id)
    if success:
        return jsonify({'status': 'success', 'message': result})
    return jsonify({'status': 'error', 'message': result}), 400

@app.route('/api/organizer/events/<event_id>/participants', methods=['GET'])
@require_organizer
def get_org_event_participants(organizer, event_id):
    success, result = eco_drives_service.get_event_participants(organizer['uid'], event_id)
    if success:
        return jsonify({'status': 'success', 'participants': result})
    return jsonify({'status': 'error', 'message': result}), 400
if __name__ == '__main__':
    from config import PORT, HOST, DEBUG
    print(f"Starting Team-X project on http://{HOST}:{PORT}")
    app.run(debug=DEBUG, host=HOST, port=PORT, threaded=True)
