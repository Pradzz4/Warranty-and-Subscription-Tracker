from fastapi import FastAPI, APIRouter, HTTPException, Depends, Response, Request, Cookie
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional, Dict, Any
import uuid
from datetime import datetime, timezone, timedelta
import requests


ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

security = HTTPBearer(auto_error=False)

# Helper functions for MongoDB datetime serialization
def prepare_for_mongo(data):
    """Convert datetime objects to ISO strings for MongoDB storage"""
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, datetime):
                data[key] = value.isoformat()
            elif isinstance(value, dict):
                data[key] = prepare_for_mongo(value)
    return data

def parse_from_mongo(data):
    """Convert ISO strings back to datetime objects"""
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, str) and key in ['created_at', 'expires_at', 'purchase_date', 'warranty_end_date', 'start_date', 'next_billing_date']:
                try:
                    dt = datetime.fromisoformat(value)
                    # Ensure timezone awareness
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    data[key] = dt
                except ValueError:
                    pass
            elif isinstance(value, dict):
                data[key] = parse_from_mongo(value)
    return data

# User Models
class User(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    
    id: str = Field(alias="_id")
    email: str
    name: str
    picture: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class UserSession(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    user_id: str
    session_token: str
    expires_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc) + timedelta(days=7))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Warranty Models
class Warranty(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    product_name: str
    category: str
    purchase_date: datetime
    purchase_price: Optional[float] = None
    warranty_end_date: datetime
    vendor: Optional[str] = None
    receipt_url: Optional[str] = None
    notes: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class WarrantyCreate(BaseModel):
    product_name: str
    category: str
    purchase_date: datetime
    purchase_price: Optional[float] = None
    warranty_end_date: datetime
    vendor: Optional[str] = None
    receipt_url: Optional[str] = None
    notes: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = Field(default_factory=dict)

class WarrantyUpdate(BaseModel):
    product_name: Optional[str] = None
    category: Optional[str] = None
    purchase_date: Optional[datetime] = None
    purchase_price: Optional[float] = None
    warranty_end_date: Optional[datetime] = None
    vendor: Optional[str] = None
    receipt_url: Optional[str] = None
    notes: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = None

# Subscription Models
class RenewalHistory(BaseModel):
    renewal_date: datetime
    amount: float
    notes: Optional[str] = None

class Subscription(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    service_name: str
    category: str
    start_date: datetime
    billing_cycle: str  # monthly, yearly, weekly
    next_billing_date: datetime
    cost: float
    vendor: Optional[str] = None
    notes: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = Field(default_factory=dict)
    renewal_history: List[RenewalHistory] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class SubscriptionCreate(BaseModel):
    service_name: str
    category: str
    start_date: datetime
    billing_cycle: str
    next_billing_date: datetime
    cost: float
    vendor: Optional[str] = None
    notes: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = Field(default_factory=dict)

class SubscriptionUpdate(BaseModel):
    service_name: Optional[str] = None
    category: Optional[str] = None
    start_date: Optional[datetime] = None
    billing_cycle: Optional[str] = None
    next_billing_date: Optional[datetime] = None
    cost: Optional[float] = None
    vendor: Optional[str] = None
    notes: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = None

# Notification Models
class Notification(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    title: str
    message: str
    type: str  # warranty_expiring, subscription_expiring
    related_id: str  # warranty or subscription ID
    is_read: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# Authentication functions
async def get_session_data_from_emergent(session_id: str):
    """Get user data from Emergent auth service using session_id"""
    try:
        headers = {'X-Session-ID': session_id}
        response = requests.get(
            'https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data',
            headers=headers,
            timeout=10
        )
        if response.status_code == 200:
            return response.json()
        return None
    except Exception as e:
        logging.error(f"Error getting session data: {e}")
        return None

async def get_current_user(request: Request, session_token: Optional[str] = Cookie(None), credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> Optional[User]:
    """Get current user from session token (cookie or Authorization header)"""
    # Try session_token cookie first, then Authorization header
    token = session_token
    if not token and credentials:
        token = credentials.credentials
    
    if not token:
        return None
    
    try:
        # Check if session exists and is valid
        session_doc = await db.user_sessions.find_one({
            "session_token": token,
            "expires_at": {"$gt": datetime.now(timezone.utc).isoformat()}
        })
        
        if not session_doc:
            return None
        
        # Get user data
        user_doc = await db.users.find_one({"id": session_doc["user_id"]})
        if user_doc:
            # Convert _id to id for Pydantic
            user_doc["_id"] = user_doc.get("id", user_doc.get("_id"))
            user_doc = parse_from_mongo(user_doc)
            return User(**user_doc)
        
        return None
    except Exception as e:
        logging.error(f"Error getting current user: {e}")
        return None

async def require_auth(current_user: User = Depends(get_current_user)) -> User:
    """Dependency that requires authentication"""
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return current_user

# Test Route
@api_router.get("/")
async def root():
    return {"message": "TrackAlert API is running!"}

# Authentication Routes
@api_router.post("/auth/session")
async def create_session(session_id: str, response: Response):
    """Process session_id from Emergent auth and create session"""
    try:
        # Get user data from Emergent
        user_data = await get_session_data_from_emergent(session_id)
        if not user_data:
            raise HTTPException(status_code=400, detail="Invalid session ID")
        
        user_id = user_data["id"]
        
        # Check if user exists, if not create new user
        existing_user = await db.users.find_one({"email": user_data["email"]})
        if not existing_user:
            user_doc = {
                "id": user_id,
                "email": user_data["email"],
                "name": user_data["name"],
                "picture": user_data.get("picture"),
                "created_at": datetime.now(timezone.utc).isoformat()
            }
            await db.users.insert_one(user_doc)
        
        # Create session in database
        session_doc = {
            "user_id": user_id,
            "session_token": user_data["session_token"],
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
            "created_at": datetime.now(timezone.utc).isoformat()
        }
        await db.user_sessions.insert_one(session_doc)
        
        # Set httpOnly cookie
        response.set_cookie(
            key="session_token",
            value=user_data["session_token"],
            max_age=7 * 24 * 60 * 60,  # 7 days
            httponly=True,
            secure=True,
            samesite="none",
            path="/"
        )
        
        return {"success": True, "user": user_data}
        
    except Exception as e:
        logging.error(f"Session creation error: {e}")
        raise HTTPException(status_code=500, detail="Session creation failed")

@api_router.get("/auth/me")
async def get_me(current_user: User = Depends(require_auth)):
    """Get current user information"""
    return current_user

@api_router.post("/auth/logout")
async def logout(response: Response, current_user: User = Depends(require_auth)):
    """Logout user and clear session"""
    try:
        # Delete session from database
        await db.user_sessions.delete_many({"user_id": current_user.id})
        
        # Clear cookie
        response.delete_cookie(
            key="session_token",
            path="/",
            secure=True,
            samesite="none"
        )
        
        return {"success": True, "message": "Logged out successfully"}
    except Exception as e:
        logging.error(f"Logout error: {e}")
        raise HTTPException(status_code=500, detail="Logout failed")

# Warranty Routes
@api_router.post("/warranties", response_model=Warranty)
async def create_warranty(warranty_data: WarrantyCreate, current_user: User = Depends(require_auth)):
    """Create a new warranty"""
    try:
        warranty_dict = warranty_data.model_dump()
        warranty = Warranty(user_id=current_user.id, **warranty_dict)
        
        doc = prepare_for_mongo(warranty.model_dump())
        await db.warranties.insert_one(doc)
        
        return warranty
    except Exception as e:
        logging.error(f"Error creating warranty: {e}")
        raise HTTPException(status_code=500, detail="Failed to create warranty")

@api_router.get("/warranties", response_model=List[Warranty])
async def get_warranties(current_user: User = Depends(require_auth)):
    """Get all warranties for current user"""
    try:
        warranties = await db.warranties.find({"user_id": current_user.id}, {"_id": 0}).to_list(1000)
        return [Warranty(**parse_from_mongo(w)) for w in warranties]
    except Exception as e:
        logging.error(f"Error getting warranties: {e}")
        raise HTTPException(status_code=500, detail="Failed to get warranties")

@api_router.get("/warranties/{warranty_id}", response_model=Warranty)
async def get_warranty(warranty_id: str, current_user: User = Depends(require_auth)):
    """Get specific warranty"""
    try:
        warranty = await db.warranties.find_one({"id": warranty_id, "user_id": current_user.id}, {"_id": 0})
        if not warranty:
            raise HTTPException(status_code=404, detail="Warranty not found")
        return Warranty(**parse_from_mongo(warranty))
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error getting warranty: {e}")
        raise HTTPException(status_code=500, detail="Failed to get warranty")

@api_router.put("/warranties/{warranty_id}", response_model=Warranty)
async def update_warranty(warranty_id: str, warranty_data: WarrantyUpdate, current_user: User = Depends(require_auth)):
    """Update warranty"""
    try:
        # Get existing warranty
        existing = await db.warranties.find_one({"id": warranty_id, "user_id": current_user.id}, {"_id": 0})
        if not existing:
            raise HTTPException(status_code=404, detail="Warranty not found")
        
        # Update with new data
        update_data = warranty_data.model_dump(exclude_unset=True)
        update_data = prepare_for_mongo(update_data)
        
        await db.warranties.update_one(
            {"id": warranty_id, "user_id": current_user.id},
            {"$set": update_data}
        )
        
        # Get updated warranty
        updated = await db.warranties.find_one({"id": warranty_id, "user_id": current_user.id}, {"_id": 0})
        return Warranty(**parse_from_mongo(updated))
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error updating warranty: {e}")
        raise HTTPException(status_code=500, detail="Failed to update warranty")

@api_router.delete("/warranties/{warranty_id}")
async def delete_warranty(warranty_id: str, current_user: User = Depends(require_auth)):
    """Delete warranty"""
    try:
        result = await db.warranties.delete_one({"id": warranty_id, "user_id": current_user.id})
        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Warranty not found")
        return {"success": True, "message": "Warranty deleted successfully"}
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error deleting warranty: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete warranty")

# Subscription Routes
@api_router.post("/subscriptions", response_model=Subscription)
async def create_subscription(subscription_data: SubscriptionCreate, current_user: User = Depends(require_auth)):
    """Create a new subscription"""
    try:
        subscription_dict = subscription_data.model_dump()
        subscription = Subscription(user_id=current_user.id, **subscription_dict)
        
        doc = prepare_for_mongo(subscription.model_dump())
        await db.subscriptions.insert_one(doc)
        
        return subscription
    except Exception as e:
        logging.error(f"Error creating subscription: {e}")
        raise HTTPException(status_code=500, detail="Failed to create subscription")

@api_router.get("/subscriptions", response_model=List[Subscription])
async def get_subscriptions(current_user: User = Depends(require_auth)):
    """Get all subscriptions for current user"""
    try:
        subscriptions = await db.subscriptions.find({"user_id": current_user.id}, {"_id": 0}).to_list(1000)
        return [Subscription(**parse_from_mongo(s)) for s in subscriptions]
    except Exception as e:
        logging.error(f"Error getting subscriptions: {e}")
        raise HTTPException(status_code=500, detail="Failed to get subscriptions")

@api_router.get("/subscriptions/{subscription_id}", response_model=Subscription)
async def get_subscription(subscription_id: str, current_user: User = Depends(require_auth)):
    """Get specific subscription"""
    try:
        subscription = await db.subscriptions.find_one({"id": subscription_id, "user_id": current_user.id}, {"_id": 0})
        if not subscription:
            raise HTTPException(status_code=404, detail="Subscription not found")
        return Subscription(**parse_from_mongo(subscription))
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error getting subscription: {e}")
        raise HTTPException(status_code=500, detail="Failed to get subscription")

@api_router.put("/subscriptions/{subscription_id}", response_model=Subscription)
async def update_subscription(subscription_id: str, subscription_data: SubscriptionUpdate, current_user: User = Depends(require_auth)):
    """Update subscription"""
    try:
        # Get existing subscription
        existing = await db.subscriptions.find_one({"id": subscription_id, "user_id": current_user.id}, {"_id": 0})
        if not existing:
            raise HTTPException(status_code=404, detail="Subscription not found")
        
        # Update with new data
        update_data = subscription_data.model_dump(exclude_unset=True)
        update_data = prepare_for_mongo(update_data)
        
        await db.subscriptions.update_one(
            {"id": subscription_id, "user_id": current_user.id},
            {"$set": update_data}
        )
        
        # Get updated subscription
        updated = await db.subscriptions.find_one({"id": subscription_id, "user_id": current_user.id}, {"_id": 0})
        return Subscription(**parse_from_mongo(updated))
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error updating subscription: {e}")
        raise HTTPException(status_code=500, detail="Failed to update subscription")

@api_router.delete("/subscriptions/{subscription_id}")
async def delete_subscription(subscription_id: str, current_user: User = Depends(require_auth)):
    """Delete subscription"""
    try:
        result = await db.subscriptions.delete_one({"id": subscription_id, "user_id": current_user.id})
        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Subscription not found")
        return {"success": True, "message": "Subscription deleted successfully"}
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error deleting subscription: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete subscription")

# Notification Routes
@api_router.get("/notifications", response_model=List[Notification])
async def get_notifications(current_user: User = Depends(require_auth)):
    """Get user notifications"""
    try:
        # Check for expiring warranties (within 30 days)
        thirty_days_from_now = datetime.now(timezone.utc) + timedelta(days=30)
        expiring_warranties = await db.warranties.find({
            "user_id": current_user.id,
            "warranty_end_date": {"$lte": thirty_days_from_now.isoformat()}
        }, {"_id": 0}).to_list(100)
        
        # Check for expiring subscriptions (within 7 days)
        seven_days_from_now = datetime.now(timezone.utc) + timedelta(days=7)
        expiring_subscriptions = await db.subscriptions.find({
            "user_id": current_user.id,
            "next_billing_date": {"$lte": seven_days_from_now.isoformat()}
        }, {"_id": 0}).to_list(100)
        
        notifications = []
        
        # Create warranty notifications
        for warranty in expiring_warranties:
            warranty = parse_from_mongo(warranty)
            days_until_expiry = (warranty["warranty_end_date"] - datetime.now(timezone.utc)).days
            notification = Notification(
                user_id=current_user.id,
                title="Warranty Expiring Soon",
                message=f"Your {warranty['product_name']} warranty expires in {days_until_expiry} days",
                type="warranty_expiring",
                related_id=warranty["id"]
            )
            notifications.append(notification)
        
        # Create subscription notifications
        for subscription in expiring_subscriptions:
            subscription = parse_from_mongo(subscription)
            days_until_billing = (subscription["next_billing_date"] - datetime.now(timezone.utc)).days
            notification = Notification(
                user_id=current_user.id,
                title="Subscription Renewal Soon",
                message=f"Your {subscription['service_name']} subscription renews in {days_until_billing} days",
                type="subscription_expiring",
                related_id=subscription["id"]
            )
            notifications.append(notification)
        
        return notifications
    except Exception as e:
        logging.error(f"Error getting notifications: {e}")
        raise HTTPException(status_code=500, detail="Failed to get notifications")

# Dashboard Statistics Route
@api_router.get("/dashboard/stats")
async def get_dashboard_stats(current_user: User = Depends(require_auth)):
    """Get dashboard statistics"""
    try:
        # Count totals
        warranty_count = await db.warranties.count_documents({"user_id": current_user.id})
        subscription_count = await db.subscriptions.count_documents({"user_id": current_user.id})
        
        # Count expiring items
        thirty_days_from_now = datetime.now(timezone.utc) + timedelta(days=30)
        seven_days_from_now = datetime.now(timezone.utc) + timedelta(days=7)
        
        expiring_warranties = await db.warranties.count_documents({
            "user_id": current_user.id,
            "warranty_end_date": {"$lte": thirty_days_from_now.isoformat()}
        })
        
        expiring_subscriptions = await db.subscriptions.count_documents({
            "user_id": current_user.id,
            "next_billing_date": {"$lte": seven_days_from_now.isoformat()}
        })
        
        # Calculate total subscription costs
        subscriptions = await db.subscriptions.find({"user_id": current_user.id}, {"_id": 0}).to_list(1000)
        total_monthly_cost = sum(s.get("cost", 0) for s in subscriptions if s.get("billing_cycle") == "monthly")
        total_yearly_cost = sum(s.get("cost", 0) for s in subscriptions if s.get("billing_cycle") == "yearly")
        
        return {
            "total_warranties": warranty_count,
            "total_subscriptions": subscription_count,
            "expiring_warranties": expiring_warranties,
            "expiring_subscriptions": expiring_subscriptions,
            "total_monthly_cost": total_monthly_cost,
            "total_yearly_cost": total_yearly_cost,
            "total_notifications": expiring_warranties + expiring_subscriptions
        }
    except Exception as e:
        logging.error(f"Error getting dashboard stats: {e}")
        raise HTTPException(status_code=500, detail="Failed to get dashboard stats")

# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()