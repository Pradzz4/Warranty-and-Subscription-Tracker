import requests
import sys
import json
from datetime import datetime, timedelta
import uuid

class WarrantySubscriptionAPITester:
    def __init__(self, base_url="https://tracknalert-1.preview.emergentagent.com"):
        self.base_url = base_url
        self.api_url = f"{base_url}/api"
        self.session_token = None
        self.user_id = None
        self.tests_run = 0
        self.tests_passed = 0
        self.test_results = []

    def log_test(self, name, success, details=""):
        """Log test result"""
        self.tests_run += 1
        if success:
            self.tests_passed += 1
            status = "✅ PASS"
        else:
            status = "❌ FAIL"
        
        result = f"{status} - {name}"
        if details:
            result += f" | {details}"
        
        print(result)
        self.test_results.append({
            "name": name,
            "success": success,
            "details": details
        })
        return success

    def run_test(self, name, method, endpoint, expected_status, data=None, headers=None):
        """Run a single API test"""
        url = f"{self.api_url}/{endpoint}"
        test_headers = {'Content-Type': 'application/json'}
        
        if self.session_token:
            test_headers['Authorization'] = f'Bearer {self.session_token}'
        
        if headers:
            test_headers.update(headers)

        try:
            if method == 'GET':
                response = requests.get(url, headers=test_headers, timeout=10)
            elif method == 'POST':
                response = requests.post(url, json=data, headers=test_headers, timeout=10)
            elif method == 'PUT':
                response = requests.put(url, json=data, headers=test_headers, timeout=10)
            elif method == 'DELETE':
                response = requests.delete(url, headers=test_headers, timeout=10)

            success = response.status_code == expected_status
            details = f"Status: {response.status_code}"
            
            if success and response.content:
                try:
                    response_data = response.json()
                    details += f" | Response: {json.dumps(response_data, default=str)[:100]}..."
                    return self.log_test(name, True, details), response_data
                except:
                    return self.log_test(name, True, details), {}
            elif not success:
                try:
                    error_data = response.json()
                    details += f" | Error: {error_data}"
                except:
                    details += f" | Error: {response.text[:100]}"
                return self.log_test(name, False, details), {}
            
            return self.log_test(name, success, details), {}

        except Exception as e:
            return self.log_test(name, False, f"Exception: {str(e)}"), {}

    def setup_test_user(self):
        """Create test user and session in MongoDB"""
        print("\n🔧 Setting up test user and session...")
        
        # Generate test data
        timestamp = int(datetime.now().timestamp())
        self.user_id = f"test-user-{timestamp}"
        self.session_token = f"test_session_{timestamp}"
        test_email = f"test.user.{timestamp}@example.com"
        
        # MongoDB commands to create test user and session
        mongo_commands = f"""
mongosh --eval "
use('test_database');
db.users.insertOne({{
  id: '{self.user_id}',
  email: '{test_email}',
  name: 'Test User {timestamp}',
  picture: 'https://via.placeholder.com/150',
  created_at: new Date().toISOString()
}});
db.user_sessions.insertOne({{
  user_id: '{self.user_id}',
  session_token: '{self.session_token}',
  expires_at: new Date(Date.now() + 7*24*60*60*1000).toISOString(),
  created_at: new Date().toISOString()
}});
print('Test user and session created successfully');
"
        """
        
        import subprocess
        try:
            result = subprocess.run(mongo_commands, shell=True, capture_output=True, text=True, timeout=30)
            if result.returncode == 0:
                print(f"✅ Test user created: {self.user_id}")
                print(f"✅ Session token: {self.session_token}")
                return True
            else:
                print(f"❌ MongoDB setup failed: {result.stderr}")
                return False
        except Exception as e:
            print(f"❌ MongoDB setup error: {e}")
            return False

    def cleanup_test_data(self):
        """Clean up test data from MongoDB"""
        print("\n🧹 Cleaning up test data...")
        
        mongo_cleanup = f"""
mongosh --eval "
use('test_database');
db.users.deleteMany({{email: /test\\.user\\./}});
db.user_sessions.deleteMany({{session_token: /test_session/}});
db.warranties.deleteMany({{user_id: '{self.user_id}'}});
db.subscriptions.deleteMany({{user_id: '{self.user_id}'}});
print('Test data cleaned up');
"
        """
        
        import subprocess
        try:
            subprocess.run(mongo_cleanup, shell=True, timeout=30)
            print("✅ Test data cleaned up")
        except Exception as e:
            print(f"⚠️ Cleanup warning: {e}")

    def test_basic_endpoints(self):
        """Test basic API endpoints"""
        print("\n📡 Testing Basic Endpoints...")
        
        # Test root endpoint
        self.run_test("API Root", "GET", "", 200)

    def test_authentication(self):
        """Test authentication endpoints"""
        print("\n🔐 Testing Authentication...")
        
        # Store current token
        current_token = self.session_token
        
        # Test /auth/me without token (should fail)
        self.session_token = None
        self.run_test("Auth Me (No Token)", "GET", "auth/me", 401)
        
        # Restore token for valid test
        self.session_token = current_token
        
        # Test /auth/me with valid token
        self.run_test("Auth Me (Valid Token)", "GET", "auth/me", 200)

    def test_warranty_crud(self):
        """Test warranty CRUD operations"""
        print("\n📋 Testing Warranty CRUD...")
        
        # Test get warranties (empty)
        self.run_test("Get Warranties (Empty)", "GET", "warranties", 200)
        
        # Test create warranty
        warranty_data = {
            "product_name": "Test Laptop",
            "category": "Electronics",
            "purchase_date": "2024-01-15T00:00:00Z",
            "purchase_price": 999.99,
            "warranty_end_date": "2026-01-15T00:00:00Z",
            "vendor": "Test Vendor",
            "notes": "Test warranty for laptop"
        }
        
        success, response = self.run_test("Create Warranty", "POST", "warranties", 200, warranty_data)
        warranty_id = None
        if success and response:
            warranty_id = response.get('id')
        
        # Test get warranties (should have 1)
        self.run_test("Get Warranties (With Data)", "GET", "warranties", 200)
        
        if warranty_id:
            # Test get specific warranty
            self.run_test("Get Specific Warranty", "GET", f"warranties/{warranty_id}", 200)
            
            # Test update warranty
            update_data = {
                "product_name": "Updated Test Laptop",
                "notes": "Updated notes"
            }
            self.run_test("Update Warranty", "PUT", f"warranties/{warranty_id}", 200, update_data)
            
            # Test delete warranty
            self.run_test("Delete Warranty", "DELETE", f"warranties/{warranty_id}", 200)
        
        # Test get non-existent warranty
        self.run_test("Get Non-existent Warranty", "GET", "warranties/non-existent", 404)

    def test_subscription_crud(self):
        """Test subscription CRUD operations"""
        print("\n💳 Testing Subscription CRUD...")
        
        # Test get subscriptions (empty)
        self.run_test("Get Subscriptions (Empty)", "GET", "subscriptions", 200)
        
        # Test create subscription
        subscription_data = {
            "service_name": "Netflix",
            "category": "Streaming",
            "start_date": "2024-01-01T00:00:00Z",
            "billing_cycle": "monthly",
            "next_billing_date": "2024-02-01T00:00:00Z",
            "cost": 15.99,
            "vendor": "Netflix Inc",
            "notes": "Premium subscription"
        }
        
        success, response = self.run_test("Create Subscription", "POST", "subscriptions", 200, subscription_data)
        subscription_id = None
        if success and response:
            subscription_id = response.get('id')
        
        # Test get subscriptions (should have 1)
        self.run_test("Get Subscriptions (With Data)", "GET", "subscriptions", 200)
        
        if subscription_id:
            # Test get specific subscription
            self.run_test("Get Specific Subscription", "GET", f"subscriptions/{subscription_id}", 200)
            
            # Test update subscription
            update_data = {
                "service_name": "Netflix Premium",
                "cost": 19.99
            }
            self.run_test("Update Subscription", "PUT", f"subscriptions/{subscription_id}", 200, update_data)
            
            # Test delete subscription
            self.run_test("Delete Subscription", "DELETE", f"subscriptions/{subscription_id}", 200)
        
        # Test get non-existent subscription
        self.run_test("Get Non-existent Subscription", "GET", "subscriptions/non-existent", 404)

    def test_dashboard_and_notifications(self):
        """Test dashboard stats and notifications"""
        print("\n📊 Testing Dashboard & Notifications...")
        
        # Create some test data first
        warranty_data = {
            "product_name": "Expiring Warranty",
            "category": "Electronics",
            "purchase_date": "2024-01-01T00:00:00Z",
            "warranty_end_date": (datetime.now() + timedelta(days=15)).isoformat(),
            "purchase_price": 500.00
        }
        
        subscription_data = {
            "service_name": "Expiring Subscription",
            "category": "Software",
            "start_date": "2024-01-01T00:00:00Z",
            "billing_cycle": "monthly",
            "next_billing_date": (datetime.now() + timedelta(days=3)).isoformat(),
            "cost": 29.99
        }
        
        # Create test items
        self.run_test("Create Test Warranty for Notifications", "POST", "warranties", 200, warranty_data)
        self.run_test("Create Test Subscription for Notifications", "POST", "subscriptions", 200, subscription_data)
        
        # Test dashboard stats
        self.run_test("Get Dashboard Stats", "GET", "dashboard/stats", 200)
        
        # Test notifications
        self.run_test("Get Notifications", "GET", "notifications", 200)

    def run_all_tests(self):
        """Run all tests"""
        print("🚀 Starting Warranty & Subscription Tracker API Tests")
        print(f"🌐 Testing against: {self.base_url}")
        
        # Setup test user
        if not self.setup_test_user():
            print("❌ Failed to setup test user. Aborting tests.")
            return False
        
        try:
            # Run test suites
            self.test_basic_endpoints()
            self.test_authentication()
            self.test_warranty_crud()
            self.test_subscription_crud()
            self.test_dashboard_and_notifications()
            
            # Test logout at the end
            print("\n🚪 Testing Logout...")
            self.run_test("Logout", "POST", "auth/logout", 200)
            
        finally:
            # Always cleanup
            self.cleanup_test_data()
        
        # Print summary
        print(f"\n📊 Test Summary:")
        print(f"Tests Run: {self.tests_run}")
        print(f"Tests Passed: {self.tests_passed}")
        print(f"Tests Failed: {self.tests_run - self.tests_passed}")
        print(f"Success Rate: {(self.tests_passed/self.tests_run*100):.1f}%")
        
        return self.tests_passed == self.tests_run

def main():
    tester = WarrantySubscriptionAPITester()
    success = tester.run_all_tests()
    return 0 if success else 1

if __name__ == "__main__":
    sys.exit(main())