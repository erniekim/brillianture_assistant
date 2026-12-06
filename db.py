import os
import mysql.connector
from dotenv import load_dotenv

# Load the .env file (project root .env)
load_dotenv()

def get_connection():
    """Return a MySQL connection.

    When running inside a Docker container:
      - host="mysql": connect via the Docker Compose network container name
      - host="host.docker.internal": connect to the host machine's MySQL (macOS/Windows)

    When running locally:
      - host="127.0.0.1": connect to local MySQL
    """
    # Check whether running inside a Docker container (PROJECT_DIR == /app means inside container)
    is_in_container = os.path.dirname(os.path.abspath(__file__)) == "/app"
    
    if is_in_container:
        host = "mysql"    # Docker Compose service name
    else:
        host = "127.0.0.1"    # Local execution
    
    return mysql.connector.connect(
        host=host,
        user="root",
        password=os.getenv("MYSQL_ROOT_PASSWORD"),
        # os.getenv("MYSQL_ROOT_PASSWORD", ""),
        database=os.getenv("MYSQL_DATABASE")
     )
