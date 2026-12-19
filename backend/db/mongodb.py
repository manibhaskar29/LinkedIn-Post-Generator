from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
import os

load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI")
if not MONGODB_URI:
    MONGODB_URI = "mongodb://localhost:27017"

client = AsyncIOMotorClient(MONGODB_URI)

database = client.linkedin_post_generator_db
db = database  # Alias for consistency
