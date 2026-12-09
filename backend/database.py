import os
import sqlite3
from datetime import datetime, timezone
from backend.config import DATABASE_PATH

DATABASE = DATABASE_PATH


# ==============================================================================
# RecoverAI - Payment Attempt & Recovery State Enums / Constants
# ==============================================================================

class PaymentAttemptStatus:
    CREATED = 'CREATED'
    AUTHORIZED = 'AUTHORIZED'
    PAID = 'PAID'
    FAILED = 'FAILED'
    ABANDONED = 'ABANDONED'

    ALL = {CREATED, AUTHORIZED, PAID, FAILED, ABANDONED}


class RecoveryStatus:
    NOT_ELIGIBLE = 'NOT_ELIGIBLE'
    PENDING = 'PENDING'
    DIAGNOSING = 'DIAGNOSING'
    ACTION_SELECTED = 'ACTION_SELECTED'
    ACTIONED = 'ACTIONED'
    RECOVERED = 'RECOVERED'
    ESCALATED = 'ESCALATED'
    STOPPED = 'STOPPED'
    EXPIRED = 'EXPIRED'

    ALL = {
        NOT_ELIGIBLE,
        PENDING,
        DIAGNOSING,
        ACTION_SELECTED,
        ACTIONED,
        RECOVERED,
        ESCALATED,
        STOPPED,
        EXPIRED,
    }


# Convenience Aliases
PAYMENT_STATUS_CREATED = PaymentAttemptStatus.CREATED
PAYMENT_STATUS_AUTHORIZED = PaymentAttemptStatus.AUTHORIZED
PAYMENT_STATUS_PAID = PaymentAttemptStatus.PAID
PAYMENT_STATUS_FAILED = PaymentAttemptStatus.FAILED
PAYMENT_STATUS_ABANDONED = PaymentAttemptStatus.ABANDONED

RECOVERY_STATUS_NOT_ELIGIBLE = RecoveryStatus.NOT_ELIGIBLE
RECOVERY_STATUS_PENDING = RecoveryStatus.PENDING
RECOVERY_STATUS_DIAGNOSING = RecoveryStatus.DIAGNOSING
RECOVERY_STATUS_ACTION_SELECTED = RecoveryStatus.ACTION_SELECTED
RECOVERY_STATUS_ACTIONED = RecoveryStatus.ACTIONED
RECOVERY_STATUS_RECOVERED = RecoveryStatus.RECOVERED
RECOVERY_STATUS_ESCALATED = RecoveryStatus.ESCALATED
RECOVERY_STATUS_STOPPED = RecoveryStatus.STOPPED
RECOVERY_STATUS_EXPIRED = RecoveryStatus.EXPIRED


def get_db():
    """Get database connection"""
    db_dir = os.path.dirname(os.path.abspath(DATABASE))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initialize the database with users and listings tables"""
    conn = get_db()
    
    # Users table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            phone TEXT,
            password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'farmer',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Listings table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS listings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            owner_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            email TEXT,
            contact_method TEXT NOT NULL,
            category TEXT NOT NULL,
            equipment_name TEXT NOT NULL,
            brand TEXT NOT NULL,
            year INTEGER,
            condition TEXT NOT NULL,
            power_spec TEXT,
            state TEXT NOT NULL,
            district TEXT NOT NULL,
            village_city TEXT NOT NULL,
            pincode TEXT NOT NULL,
            landmark TEXT,
            service_radius TEXT NOT NULL,
            pricing_type TEXT NOT NULL,
            price REAL NOT NULL,
            min_duration TEXT,
            available_from DATE NOT NULL,
            available_till DATE,
            transport_included TEXT NOT NULL,
            transport_charge REAL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            rules TEXT,
            main_image TEXT,
            additional_images TEXT,
            status TEXT DEFAULT 'available',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    
    # Rentals table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS rentals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            listing_id INTEGER NOT NULL,
            start_date DATE NOT NULL,
            end_date DATE NOT NULL,
            days INTEGER NOT NULL,
            total_amount REAL NOT NULL,
            status TEXT DEFAULT 'Active',
            renter_address TEXT,
            location_of_use TEXT,
            contract_path TEXT,
            payment_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (listing_id) REFERENCES listings(id)
        )
    ''')
    
    # Add new columns to existing rentals table if they don't exist
    try:
        cursor = conn.execute("PRAGMA table_info(rentals)")
        columns = [row[1] for row in cursor.fetchall()]
        if 'renter_address' not in columns:
            conn.execute('ALTER TABLE rentals ADD COLUMN renter_address TEXT')
        if 'location_of_use' not in columns:
            conn.execute('ALTER TABLE rentals ADD COLUMN location_of_use TEXT')
        if 'contract_path' not in columns:
            conn.execute('ALTER TABLE rentals ADD COLUMN contract_path TEXT')
        if 'payment_id' not in columns:
            conn.execute('ALTER TABLE rentals ADD COLUMN payment_id TEXT')
    except sqlite3.OperationalError:
        pass

    # Mechanics table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS mechanics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            email TEXT,
            experience_years INTEGER,
            specialization TEXT NOT NULL,
            service_locations TEXT NOT NULL,
            base_charge REAL NOT NULL,
            description TEXT,
            is_available INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')

    # Mechanic service requests table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS mechanic_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mechanic_id INTEGER NOT NULL,
            farmer_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            location TEXT NOT NULL,
            issue_description TEXT NOT NULL,
            status TEXT DEFAULT 'Pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (mechanic_id) REFERENCES mechanics(id)
        )
    ''')
    
    # Notifications table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            related_id INTEGER,
            related_type TEXT,
            is_read INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    
    # Add phone and role columns if they don't exist (for existing databases)
    try:
        cursor = conn.execute("PRAGMA table_info(users)")
        columns = [row[1] for row in cursor.fetchall()]
        if 'phone' not in columns:
            conn.execute('ALTER TABLE users ADD COLUMN phone TEXT')
        if 'role' not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'farmer'")
    except sqlite3.OperationalError:
        pass

    # WhatsApp persistent sessions table (SQLite fallback when REDIS_URL is not configured)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS whatsapp_sessions (
            phone TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Add status column to listings table if it doesn't exist (for existing databases)
    try:
        cursor = conn.execute("PRAGMA table_info(listings)")
        columns = [row[1] for row in cursor.fetchall()]
        if 'status' not in columns:
            conn.execute('ALTER TABLE listings ADD COLUMN status TEXT DEFAULT "available"')
            # Update existing listings to have 'available' status
            conn.execute('UPDATE listings SET status = "available" WHERE status IS NULL')
    except sqlite3.OperationalError:
        pass

    # RecoverAI: Payment attempts table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS payment_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rental_id INTEGER NOT NULL,
            razorpay_order_id TEXT,
            razorpay_payment_id TEXT,
            amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            status TEXT NOT NULL DEFAULT 'CREATED',
            failure_code TEXT,
            failure_reason TEXT,
            failure_source TEXT,
            attempt_number INTEGER NOT NULL DEFAULT 1,
            recovery_status TEXT NOT NULL DEFAULT 'NOT_ELIGIBLE',
            recovery_action TEXT,
            recovery_reason TEXT,
            risk_level TEXT,
            parent_attempt_id INTEGER,
            is_simulated INTEGER NOT NULL DEFAULT 0,
            is_demo INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP,
            FOREIGN KEY (rental_id) REFERENCES rentals(id)
        )
    ''')

    # RecoverAI: Indexes for efficient lookup and state scanning
    conn.execute('CREATE INDEX IF NOT EXISTS idx_payment_attempts_rental_id ON payment_attempts(rental_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_payment_attempts_order_id ON payment_attempts(razorpay_order_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_payment_attempts_payment_id ON payment_attempts(razorpay_payment_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_payment_attempts_status ON payment_attempts(status)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_payment_attempts_recovery_status ON payment_attempts(recovery_status)')

    # RecoverAI: Migration safety for existing databases
    try:
        cursor = conn.execute("PRAGMA table_info(payment_attempts)")
        existing_cols = {row[1] for row in cursor.fetchall()}
        columns_to_ensure = [
            ('rental_id', 'INTEGER NOT NULL DEFAULT 0'),
            ('razorpay_order_id', 'TEXT'),
            ('razorpay_payment_id', 'TEXT'),
            ('amount', 'REAL NOT NULL DEFAULT 0.0'),
            ('currency', "TEXT NOT NULL DEFAULT 'INR'"),
            ('status', "TEXT NOT NULL DEFAULT 'CREATED'"),
            ('failure_code', 'TEXT'),
            ('failure_reason', 'TEXT'),
            ('failure_source', 'TEXT'),
            ('attempt_number', 'INTEGER NOT NULL DEFAULT 1'),
            ('recovery_status', "TEXT NOT NULL DEFAULT 'NOT_ELIGIBLE'"),
            ('recovery_action', 'TEXT'),
            ('recovery_reason', 'TEXT'),
            ('risk_level', 'TEXT'),
            ('expected_recovery_value', 'REAL'),
            ('parent_attempt_id', 'INTEGER'),
            ('is_simulated', 'INTEGER NOT NULL DEFAULT 0'),
            ('is_demo', 'INTEGER NOT NULL DEFAULT 0'),
            ('created_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP'),
            ('updated_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP'),
            ('resolved_at', 'TIMESTAMP'),
        ]
        for col_name, col_type in columns_to_ensure:
            if col_name not in existing_cols:
                conn.execute(f'ALTER TABLE payment_attempts ADD COLUMN {col_name} {col_type}')
    except sqlite3.OperationalError:
        pass

    # RecoverAI: Webhook idempotency events table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS razorpay_webhook_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE,
            event_type TEXT NOT NULL,
            razorpay_order_id TEXT,
            razorpay_payment_id TEXT,
            payload TEXT,
            processing_status TEXT NOT NULL DEFAULT 'RECEIVED',
            received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            processed_at TIMESTAMP
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_webhook_events_event_id ON razorpay_webhook_events(event_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_webhook_events_order_id ON razorpay_webhook_events(razorpay_order_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_webhook_events_payment_id ON razorpay_webhook_events(razorpay_payment_id)')

    try:
        cursor = conn.execute("PRAGMA table_info(razorpay_webhook_events)")
        existing_wh_cols = {row[1] for row in cursor.fetchall()}
        wh_cols_to_ensure = [
            ('event_id', 'TEXT'),
            ('event_type', 'TEXT NOT NULL DEFAULT ""'),
            ('razorpay_order_id', 'TEXT'),
            ('razorpay_payment_id', 'TEXT'),
            ('payload', 'TEXT'),
            ('processing_status', "TEXT NOT NULL DEFAULT 'RECEIVED'"),
            ('received_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP'),
            ('processed_at', 'TIMESTAMP'),
        ]
        for col_name, col_type in wh_cols_to_ensure:
            if col_name not in existing_wh_cols:
                conn.execute(f'ALTER TABLE razorpay_webhook_events ADD COLUMN {col_name} {col_type}')
    except sqlite3.OperationalError:
        pass

    # RecoverAI: AI Diagnosis observability table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS recovery_diagnoses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id INTEGER NOT NULL,
            model_provider TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            diagnosis TEXT NOT NULL,
            failure_category TEXT,
            confidence REAL NOT NULL,
            likely_cause TEXT,
            recommended_intervention TEXT NOT NULL,
            customer_explanation TEXT,
            merchant_explanation TEXT,
            reasoning_factors TEXT,
            fallback_used INTEGER DEFAULT 0,
            raw_response TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (attempt_id) REFERENCES payment_attempts(id)
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_diagnoses_attempt_id ON recovery_diagnoses(attempt_id)')

    try:
        cursor = conn.execute("PRAGMA table_info(recovery_diagnoses)")
        existing_diag_cols = {row[1] for row in cursor.fetchall()}
        diag_cols_to_ensure = [
            ('attempt_id', 'INTEGER NOT NULL DEFAULT 0'),
            ('model_provider', 'TEXT NOT NULL DEFAULT "unknown"'),
            ('policy_version', 'TEXT NOT NULL DEFAULT ""'),
            ('diagnosis', 'TEXT NOT NULL DEFAULT ""'),
            ('failure_category', 'TEXT'),
            ('confidence', 'REAL NOT NULL DEFAULT 0.0'),
            ('likely_cause', 'TEXT'),
            ('recommended_intervention', 'TEXT NOT NULL DEFAULT "STOP"'),
            ('customer_explanation', 'TEXT'),
            ('merchant_explanation', 'TEXT'),
            ('reasoning_factors', 'TEXT'),
            ('fallback_used', 'INTEGER DEFAULT 0'),
            ('raw_response', 'TEXT'),
            ('created_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP'),
        ]
        for col_name, col_type in diag_cols_to_ensure:
            if col_name not in existing_diag_cols:
                conn.execute(f'ALTER TABLE recovery_diagnoses ADD COLUMN {col_name} {col_type}')
    except sqlite3.OperationalError:
        pass

    # RecoverAI: Recovery Audit Events table (immutable audit trail)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS recovery_audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id INTEGER NOT NULL,
            rental_id INTEGER,
            event_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT,
            reason TEXT,
            policy_version TEXT,
            metadata TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (attempt_id) REFERENCES payment_attempts(id)
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_audit_attempt_id ON recovery_audit_events(attempt_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_audit_event_type ON recovery_audit_events(event_type)')

    # RecoverAI: Payment Links table (idempotent payment link storage)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS recovery_payment_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id INTEGER NOT NULL UNIQUE,
            rental_id INTEGER NOT NULL,
            razorpay_payment_link_id TEXT NOT NULL UNIQUE,
            payment_link_url TEXT NOT NULL,
            amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'CREATED',
            expires_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (attempt_id) REFERENCES payment_attempts(id)
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_payment_links_attempt_id ON recovery_payment_links(attempt_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_payment_links_link_id ON recovery_payment_links(razorpay_payment_link_id)')

    # RecoverAI: Recovery Nudges table (communication log & duplicate prevention)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS recovery_nudges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id INTEGER NOT NULL,
            rental_id INTEGER NOT NULL,
            channel TEXT NOT NULL DEFAULT 'whatsapp',
            message_type TEXT NOT NULL DEFAULT 'payment_recovery',
            recipient_phone TEXT,
            message_body TEXT NOT NULL,
            delivery_status TEXT NOT NULL DEFAULT 'SENT',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (attempt_id) REFERENCES payment_attempts(id)
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_nudges_attempt_id ON recovery_nudges(attempt_id)')

    # RecoverAI: Recovery Escalations table (merchant review items)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS recovery_escalations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id INTEGER NOT NULL,
            rental_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            failure_reason TEXT,
            risk_level TEXT NOT NULL,
            ai_diagnosis TEXT,
            policy_decision TEXT NOT NULL,
            recommended_next_step TEXT,
            status TEXT NOT NULL DEFAULT 'OPEN',
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (attempt_id) REFERENCES payment_attempts(id),
            FOREIGN KEY (rental_id) REFERENCES rentals(id)
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_escalations_attempt_id ON recovery_escalations(attempt_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_recovery_escalations_status ON recovery_escalations(status)')

    conn.commit()
    conn.close()

def add_default_listings():
    """Add sample listings if database is empty"""
    conn = get_db()
    existing_listings = conn.execute('SELECT COUNT(*) as count FROM listings').fetchone()
    existing_users = conn.execute('SELECT COUNT(*) as count FROM users').fetchone()
    
    # Only add default listings if listings table is empty and at least one user exists
    if existing_listings['count'] == 0 and existing_users['count'] > 0:
        # Get first user ID
        first_user = conn.execute('SELECT id FROM users LIMIT 1').fetchone()
        user_id = first_user['id'] if first_user else 1
        # Sample listings data
        sample_listings = [
            {
                'user_id': user_id,
                'owner_name': 'Rajesh Kumar',
                'phone': '+91 9876543210',
                'email': 'rajesh@example.com',
                'contact_method': 'WhatsApp',
                'category': 'Tractor',
                'equipment_name': 'Mahindra 575 DI',
                'brand': 'Mahindra',
                'year': 2020,
                'condition': 'Good',
                'power_spec': '65 HP',
                'state': 'Maharashtra',
                'district': 'Pune',
                'village_city': 'Baramati',
                'pincode': '413102',
                'landmark': 'Near Bus Stand',
                'service_radius': 'within 25 km',
                'pricing_type': 'Per day',
                'price': 2500.0,
                'min_duration': '1 day',
                'available_from': '2024-01-01',
                'available_till': None,
                'transport_included': 'Yes',
                'transport_charge': None,
                'title': '65 HP Mahindra Tractor with Trolley',
                'description': 'Well-maintained Mahindra 575 DI tractor available for rent. Comes with trolley. Perfect for farming operations. Regular servicing done. Diesel by renter.',
                'rules': 'Diesel by renter. Operator must be provided. Advance payment required.',
                'main_image': None,
                'additional_images': None
            },
            {
                'user_id': user_id,
                'owner_name': 'Priya Sharma',
                'phone': '+91 9876543211',
                'email': 'priya@example.com',
                'contact_method': 'Call',
                'category': 'Harvester',
                'equipment_name': 'John Deere S685',
                'brand': 'John Deere',
                'year': 2019,
                'condition': 'Good',
                'power_spec': '450 HP',
                'state': 'Maharashtra',
                'district': 'Nashik',
                'village_city': 'Nashik',
                'pincode': '422001',
                'landmark': 'Near Agricultural College',
                'service_radius': 'within 30 km',
                'pricing_type': 'Per acre',
                'price': 3500.0,
                'min_duration': '5 acres',
                'available_from': '2024-01-01',
                'available_till': '2024-12-31',
                'transport_included': 'No',
                'transport_charge': 5000.0,
                'title': 'John Deere Combine Harvester',
                'description': 'High-capacity combine harvester suitable for wheat, rice, and soybean harvesting. Excellent condition with all attachments.',
                'rules': 'Minimum 5 acres. Fuel by renter. Experienced operator available at extra cost.',
                'main_image': None,
                'additional_images': None
            },
            {
                'user_id': user_id,
                'owner_name': 'Amit Patel',
                'phone': '+91 9876543212',
                'email': 'amit@example.com',
                'contact_method': 'WhatsApp',
                'category': 'Sprayer',
                'equipment_name': 'Mahindra 475 DI with Boom Sprayer',
                'brand': 'Mahindra',
                'year': 2021,
                'condition': 'New',
                'power_spec': '47 HP',
                'state': 'Gujarat',
                'district': 'Ahmedabad',
                'village_city': 'Ahmedabad',
                'pincode': '380001',
                'landmark': 'Near Highway',
                'service_radius': 'only local village',
                'pricing_type': 'Per hour',
                'price': 800.0,
                'min_duration': '4 hours',
                'available_from': '2024-01-01',
                'available_till': None,
                'transport_included': 'Yes',
                'transport_charge': None,
                'title': '47 HP Tractor with Boom Sprayer',
                'description': 'New Mahindra 475 DI tractor with advanced boom sprayer. Perfect for pesticide and fertilizer application. Very efficient and easy to operate.',
                'rules': 'Minimum 4 hours. Chemical/fertilizer by renter. Proper cleaning required after use.',
                'main_image': None,
                'additional_images': None
            },
            {
                'user_id': user_id,
                'owner_name': 'Sunita Devi',
                'phone': '+91 9876543213',
                'email': 'sunita@example.com',
                'contact_method': 'SMS',
                'category': 'Pump',
                'equipment_name': 'Kirloskar 5 HP Submersible Pump',
                'brand': 'Kirloskar',
                'year': 2022,
                'condition': 'Good',
                'power_spec': '5 HP',
                'state': 'Punjab',
                'district': 'Ludhiana',
                'village_city': 'Ludhiana',
                'pincode': '141001',
                'landmark': 'Near Canal',
                'service_radius': 'within 20 km',
                'pricing_type': 'Per day',
                'price': 1200.0,
                'min_duration': '1 day',
                'available_from': '2024-01-01',
                'available_till': None,
                'transport_included': 'No',
                'transport_charge': 500.0,
                'title': '5 HP Submersible Water Pump',
                'description': 'High-quality Kirloskar submersible pump for irrigation. Excellent water output. Well maintained and serviced regularly.',
                'rules': 'Electricity connection required. Proper installation needed. Deposit required.',
                'main_image': None,
                'additional_images': None
            },
            {
                'user_id': user_id,
                'owner_name': 'Vikram Singh',
                'phone': '+91 9876543214',
                'email': 'vikram@example.com',
                'contact_method': 'Call',
                'category': 'Tiller',
                'equipment_name': 'Maschio Gaspardo Rotavator',
                'brand': 'Maschio Gaspardo',
                'year': 2020,
                'condition': 'Good',
                'power_spec': '35 HP',
                'state': 'Haryana',
                'district': 'Karnal',
                'village_city': 'Karnal',
                'pincode': '132001',
                'landmark': 'Near Market',
                'service_radius': 'within 15 km',
                'pricing_type': 'Per acre',
                'price': 2000.0,
                'min_duration': '2 acres',
                'available_from': '2024-01-01',
                'available_till': None,
                'transport_included': 'Yes',
                'transport_charge': None,
                'title': 'Rotavator for Land Preparation',
                'description': 'Efficient rotavator for land preparation and tilling. Cuts through hard soil easily. Perfect for preparing seedbeds.',
                'rules': 'Minimum 2 acres. Tractor required (can be arranged separately).',
                'main_image': None,
                'additional_images': None
            },
            {
                'user_id': user_id,
                'owner_name': 'Lakshmi Nair',
                'phone': '+91 9876543215',
                'email': 'lakshmi@example.com',
                'contact_method': 'WhatsApp',
                'category': 'Seed Drill',
                'equipment_name': 'Mahindra Seed Drill 9 Row',
                'brand': 'Mahindra',
                'year': 2021,
                'condition': 'Good',
                'power_spec': '45 HP',
                'state': 'Kerala',
                'district': 'Thrissur',
                'village_city': 'Thrissur',
                'pincode': '680001',
                'landmark': 'Near Agricultural Office',
                'service_radius': 'within 25 km',
                'pricing_type': 'Per acre',
                'price': 1800.0,
                'min_duration': '1 acre',
                'available_from': '2024-01-01',
                'available_till': '2024-06-30',
                'transport_included': 'No',
                'transport_charge': 800.0,
                'title': '9 Row Seed Drill for Precision Sowing',
                'description': 'Modern seed drill for precise seed placement. Suitable for various crops. Well maintained and calibrated.',
                'rules': 'Seeds by renter. Proper calibration required. Advance booking preferred.',
                'main_image': None,
                'additional_images': None
            }
        ]
        
        # Insert sample listings
        for listing in sample_listings:
            conn.execute('''
                INSERT INTO listings (
                    user_id, owner_name, phone, email, contact_method,
                    category, equipment_name, brand, year, condition, power_spec,
                    state, district, village_city, pincode, landmark, service_radius,
                    pricing_type, price, min_duration, available_from, available_till,
                    transport_included, transport_charge, title, description, rules,
                    main_image, additional_images
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                listing['user_id'], listing['owner_name'], listing['phone'], listing['email'], listing['contact_method'],
                listing['category'], listing['equipment_name'], listing['brand'], listing['year'], listing['condition'], listing['power_spec'],
                listing['state'], listing['district'], listing['village_city'], listing['pincode'], listing['landmark'], listing['service_radius'],
                listing['pricing_type'], listing['price'], listing['min_duration'], listing['available_from'], listing['available_till'],
                listing['transport_included'], listing['transport_charge'], listing['title'], listing['description'], listing['rules'],
                listing['main_image'], listing['additional_images']
            ))
        
        conn.commit()
    conn.close()


# ==============================================================================
# RecoverAI - Persistence Layer Helper Functions
# ==============================================================================

def _current_timestamp() -> str:
    """Return current UTC timestamp in SQLite format (YYYY-MM-DD HH:MM:SS)."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _resolve_connection(conn=None):
    """
    Resolve connection and closure flag.
    If conn is provided, the caller is responsible for commit and close.
    If conn is None, opens a new connection via get_db(), which should be closed.
    """
    if conn is not None:
        return conn, False
    return get_db(), True


def create_payment_attempt(
    rental_id: int,
    amount: float,
    currency: str = 'INR',
    razorpay_order_id: str = None,
    razorpay_payment_id: str = None,
    status: str = PaymentAttemptStatus.CREATED,
    failure_code: str = None,
    failure_reason: str = None,
    failure_source: str = None,
    attempt_number: int = None,
    recovery_status: str = RecoveryStatus.NOT_ELIGIBLE,
    recovery_action: str = None,
    recovery_reason: str = None,
    risk_level: str = None,
    expected_recovery_value: float = None,
    parent_attempt_id: int = None,
    is_simulated: int = 0,
    is_demo: int = 0,
    conn=None
) -> int:
    """
    Create a new payment attempt record in payment_attempts.
    If attempt_number is not provided (None or <= 0), it is automatically computed
    as (max(attempt_number) for rental_id) + 1.
    Returns the newly created attempt primary key ID.
    """
    db, should_close = _resolve_connection(conn)
    try:
        if attempt_number is None or attempt_number <= 0:
            cursor = db.execute(
                'SELECT COALESCE(MAX(attempt_number), 0) + 1 AS next_num FROM payment_attempts WHERE rental_id = ?',
                (int(rental_id),)
            )
            row = cursor.fetchone()
            attempt_number = row['next_num'] if row else 1

        now_str = _current_timestamp()
        cursor = db.execute('''
            INSERT INTO payment_attempts (
                rental_id, razorpay_order_id, razorpay_payment_id,
                amount, currency, status,
                failure_code, failure_reason, failure_source,
                attempt_number, recovery_status, recovery_action,
                recovery_reason, risk_level, expected_recovery_value,
                parent_attempt_id, is_simulated, is_demo, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            int(rental_id),
            razorpay_order_id,
            razorpay_payment_id,
            float(amount),
            currency,
            status,
            failure_code,
            failure_reason,
            failure_source,
            int(attempt_number),
            recovery_status,
            recovery_action,
            recovery_reason,
            risk_level,
            float(expected_recovery_value) if expected_recovery_value is not None else None,
            int(parent_attempt_id) if parent_attempt_id is not None else None,
            int(is_simulated),
            int(is_demo),
            now_str,
            now_str
        ))
        attempt_id = cursor.lastrowid
        if should_close:
            db.commit()
        return attempt_id
    finally:
        if should_close:
            db.close()


def get_payment_attempt_by_id(attempt_id: int, conn=None):
    """
    Find a single payment attempt by its primary key ID.
    Returns sqlite3.Row or None.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM payment_attempts WHERE id = ?',
            (int(attempt_id),)
        )
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def get_payment_attempts_by_rental_id(rental_id: int, conn=None):
    """
    Find all payment attempts for a given rental_id.
    Returns list of sqlite3.Row ordered by attempt_number ASC, created_at ASC.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM payment_attempts WHERE rental_id = ? ORDER BY attempt_number ASC, created_at ASC',
            (int(rental_id),)
        )
        return cursor.fetchall()
    finally:
        if should_close:
            db.close()


def get_latest_payment_attempt_for_rental(rental_id: int, conn=None):
    """
    Find the latest payment attempt for a given rental_id.
    Returns sqlite3.Row or None.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM payment_attempts WHERE rental_id = ? ORDER BY attempt_number DESC, id DESC LIMIT 1',
            (int(rental_id),)
        )
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def get_payment_attempts_by_order_id(razorpay_order_id: str, conn=None):
    """
    Find all payment attempts for a given Razorpay order ID.
    Returns list of sqlite3.Row ordered by attempt_number ASC.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM payment_attempts WHERE razorpay_order_id = ? ORDER BY attempt_number ASC',
            (str(razorpay_order_id),)
        )
        return cursor.fetchall()
    finally:
        if should_close:
            db.close()


def get_payment_attempt_by_order_id(razorpay_order_id: str, conn=None):
    """
    Find the latest payment attempt for a given Razorpay order ID.
    Returns sqlite3.Row or None.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM payment_attempts WHERE razorpay_order_id = ? ORDER BY attempt_number DESC, id DESC LIMIT 1',
            (str(razorpay_order_id),)
        )
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def get_payment_attempt_by_payment_id(razorpay_payment_id: str, conn=None):
    """
    Find payment attempt by Razorpay payment ID.
    Returns sqlite3.Row or None.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM payment_attempts WHERE razorpay_payment_id = ? LIMIT 1',
            (str(razorpay_payment_id),)
        )
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def get_payment_attempts_by_recovery_status(recovery_status: str, conn=None):
    """
    Find all payment attempts with a specific recovery status.
    Returns list of sqlite3.Row ordered by created_at ASC.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM payment_attempts WHERE recovery_status = ? ORDER BY created_at ASC',
            (str(recovery_status),)
        )
        return cursor.fetchall()
    finally:
        if should_close:
            db.close()


def update_payment_attempt_status(
    attempt_id: int,
    status: str,
    razorpay_payment_id: str = None,
    failure_code: str = None,
    failure_reason: str = None,
    failure_source: str = None,
    conn=None
) -> bool:
    """
    Update payment attempt status and optionally failure details or payment ID.
    Automatically updates the updated_at timestamp.
    Returns True if an attempt was updated, False otherwise.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        fields = ['status = ?', 'updated_at = ?']
        params = [status, now_str]

        if razorpay_payment_id is not None:
            fields.append('razorpay_payment_id = ?')
            params.append(razorpay_payment_id)
        if failure_code is not None:
            fields.append('failure_code = ?')
            params.append(failure_code)
        if failure_reason is not None:
            fields.append('failure_reason = ?')
            params.append(failure_reason)
        if failure_source is not None:
            fields.append('failure_source = ?')
            params.append(failure_source)

        params.append(int(attempt_id))
        query = f"UPDATE payment_attempts SET {', '.join(fields)} WHERE id = ?"
        cursor = db.execute(query, params)
        if should_close:
            db.commit()
        return cursor.rowcount > 0
    finally:
        if should_close:
            db.close()


def update_recovery_state(
    attempt_id: int,
    recovery_status: str,
    recovery_action: str = None,
    recovery_reason: str = None,
    risk_level: str = None,
    expected_recovery_value: float = None,
    conn=None
) -> bool:
    """
    Update recovery status and diagnostics/action metadata for a payment attempt.
    Automatically updates the updated_at timestamp.
    Returns True if an attempt was updated, False otherwise.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        fields = ['recovery_status = ?', 'updated_at = ?']
        params = [recovery_status, now_str]

        if recovery_action is not None:
            fields.append('recovery_action = ?')
            params.append(recovery_action)
        if recovery_reason is not None:
            fields.append('recovery_reason = ?')
            params.append(recovery_reason)
        if risk_level is not None:
            fields.append('risk_level = ?')
            params.append(risk_level)
        if expected_recovery_value is not None:
            fields.append('expected_recovery_value = ?')
            params.append(float(expected_recovery_value))

        params.append(int(attempt_id))
        query = f"UPDATE payment_attempts SET {', '.join(fields)} WHERE id = ?"
        cursor = db.execute(query, params)
        if should_close:
            db.commit()
        return cursor.rowcount > 0
    finally:
        if should_close:
            db.close()


def record_recovery_outcome(
    attempt_id: int,
    recovery_status: str,
    resolved_at: str = None,
    recovery_reason: str = None,
    recovery_action: str = None,
    conn=None
) -> bool:
    """
    Record the resolution of a recovery attempt (e.g. RECOVERED, STOPPED, EXPIRED, ESCALATED).
    If resolved_at is None, current UTC timestamp is used.
    Automatically updates the updated_at timestamp.
    Returns True if an attempt was updated, False otherwise.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        resolved_str = resolved_at if resolved_at is not None else now_str
        fields = ['recovery_status = ?', 'resolved_at = ?', 'updated_at = ?']
        params = [recovery_status, resolved_str, now_str]

        if recovery_reason is not None:
            fields.append('recovery_reason = ?')
            params.append(recovery_reason)
        if recovery_action is not None:
            fields.append('recovery_action = ?')
            params.append(recovery_action)

        params.append(int(attempt_id))
        query = f"UPDATE payment_attempts SET {', '.join(fields)} WHERE id = ?"
        cursor = db.execute(query, params)
        if should_close:
            db.commit()
        return cursor.rowcount > 0
    finally:
        if should_close:
            db.close()


def record_webhook_event(
    event_id: str,
    event_type: str,
    razorpay_order_id: str = None,
    razorpay_payment_id: str = None,
    payload: str = None,
    processing_status: str = 'RECEIVED',
    conn=None
) -> int:
    """
    Record an incoming Razorpay webhook delivery for idempotency tracking.
    Returns the primary key ID of the webhook event record.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            INSERT INTO razorpay_webhook_events (
                event_id, event_type, razorpay_order_id, razorpay_payment_id,
                payload, processing_status, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            str(event_id) if event_id else None,
            str(event_type),
            str(razorpay_order_id) if razorpay_order_id else None,
            str(razorpay_payment_id) if razorpay_payment_id else None,
            str(payload) if payload else None,
            processing_status,
            now_str,
        ))
        event_row_id = cursor.lastrowid
        if should_close:
            db.commit()
        return event_row_id
    finally:
        if should_close:
            db.close()


def get_webhook_event_by_event_id(event_id: str, conn=None):
    """
    Check if a webhook event with the given event_id has already been recorded.
    Returns sqlite3.Row or None.
    """
    if not event_id:
        return None
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute(
            'SELECT * FROM razorpay_webhook_events WHERE event_id = ? LIMIT 1',
            (str(event_id),)
        )
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def mark_webhook_event_processed(
    webhook_event_id: int,
    processing_status: str = 'PROCESSED',
    conn=None
) -> bool:
    """
    Mark a webhook event record with its final processing status and processed_at timestamp.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            UPDATE razorpay_webhook_events
            SET processing_status = ?, processed_at = ?
            WHERE id = ?
        ''', (processing_status, now_str, int(webhook_event_id)))
        if should_close:
            db.commit()
        return cursor.rowcount > 0
    finally:
        if should_close:
            db.close()


def record_recovery_diagnosis(
    attempt_id: int,
    model_provider: str,
    policy_version: str,
    diagnosis: str,
    failure_category: str = None,
    confidence: float = 0.0,
    likely_cause: str = None,
    recommended_intervention: str = "STOP",
    customer_explanation: str = None,
    merchant_explanation: str = None,
    reasoning_factors: str = None,
    fallback_used: bool = False,
    raw_response: str = None,
    conn=None,
) -> int:
    """
    Persist an AI/fallback diagnosis record for a payment attempt for observability and audit trails.
    Returns the primary key ID of the created recovery_diagnoses row.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            INSERT INTO recovery_diagnoses (
                attempt_id, model_provider, policy_version, diagnosis,
                failure_category, confidence, likely_cause, recommended_intervention,
                customer_explanation, merchant_explanation, reasoning_factors,
                fallback_used, raw_response, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            int(attempt_id),
            str(model_provider),
            str(policy_version),
            str(diagnosis),
            str(failure_category) if failure_category else None,
            float(confidence),
            str(likely_cause) if likely_cause else None,
            str(recommended_intervention),
            str(customer_explanation) if customer_explanation else None,
            str(merchant_explanation) if merchant_explanation else None,
            str(reasoning_factors) if reasoning_factors else None,
            1 if fallback_used else 0,
            str(raw_response) if raw_response else None,
            now_str,
        ))
        row_id = cursor.lastrowid
        if should_close:
            db.commit()
        return row_id
    finally:
        if should_close:
            db.close()


def get_recovery_diagnoses_by_attempt_id(attempt_id: int, conn=None):
    """
    Retrieve all diagnosis records for a specific payment attempt, ordered chronologically.
    Returns list of sqlite3.Row.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT * FROM recovery_diagnoses
            WHERE attempt_id = ?
            ORDER BY created_at ASC, id ASC
        ''', (int(attempt_id),))
        return cursor.fetchall()
    finally:
        if should_close:
            db.close()


def get_latest_recovery_diagnosis(attempt_id: int, conn=None):
    """
    Retrieve the most recent diagnosis record for a specific payment attempt.
    Returns sqlite3.Row or None.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT * FROM recovery_diagnoses
            WHERE attempt_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
        ''', (int(attempt_id),))
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


# ------------------------------------------------------------------------------
# RecoverAI: Recovery Audit Trail Helpers
# ------------------------------------------------------------------------------

def record_recovery_audit_event(
    attempt_id: int,
    event_type: str,
    actor: str,
    action: str = None,
    reason: str = None,
    policy_version: str = None,
    metadata: str = None,
    rental_id: int = None,
    conn=None,
) -> int:
    """
    Append an immutable event to the recovery audit trail.
    Returns the primary key ID of the created recovery_audit_events row.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            INSERT INTO recovery_audit_events (
                attempt_id, rental_id, event_type, actor, action,
                reason, policy_version, metadata, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            int(attempt_id),
            int(rental_id) if rental_id is not None else None,
            str(event_type),
            str(actor),
            str(action) if action else None,
            str(reason) if reason else None,
            str(policy_version) if policy_version else None,
            str(metadata) if metadata else None,
            now_str,
        ))
        row_id = cursor.lastrowid
        if should_close:
            db.commit()
        return row_id
    finally:
        if should_close:
            db.close()


def get_recovery_audit_events_by_attempt_id(attempt_id: int, conn=None):
    """
    Retrieve all audit events for a payment attempt in chronological order.
    Returns list of sqlite3.Row.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT * FROM recovery_audit_events
            WHERE attempt_id = ?
            ORDER BY created_at ASC, id ASC
        ''', (int(attempt_id),))
        return cursor.fetchall()
    finally:
        if should_close:
            db.close()


# ------------------------------------------------------------------------------
# RecoverAI: Recovery Payment Link Helpers
# ------------------------------------------------------------------------------

def record_recovery_payment_link(
    attempt_id: int,
    rental_id: int,
    razorpay_payment_link_id: str,
    payment_link_url: str,
    amount: float,
    status: str = 'CREATED',
    expires_at: str = None,
    conn=None,
) -> int:
    """
    Persist a Razorpay Payment Link record for an attempt.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            INSERT INTO recovery_payment_links (
                attempt_id, rental_id, razorpay_payment_link_id,
                payment_link_url, amount, status, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            int(attempt_id),
            int(rental_id),
            str(razorpay_payment_link_id),
            str(payment_link_url),
            float(amount),
            str(status),
            str(expires_at) if expires_at else None,
            now_str,
        ))
        row_id = cursor.lastrowid
        if should_close:
            db.commit()
        return row_id
    finally:
        if should_close:
            db.close()


def get_recovery_payment_link_by_attempt_id(attempt_id: int, conn=None):
    """
    Retrieve the payment link record associated with a payment attempt.
    Returns sqlite3.Row or None.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT * FROM recovery_payment_links
            WHERE attempt_id = ?
            LIMIT 1
        ''', (int(attempt_id),))
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def get_recovery_payment_link_by_link_id(link_id: str, conn=None):
    """
    Retrieve payment link record by its Razorpay payment link ID.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT * FROM recovery_payment_links
            WHERE razorpay_payment_link_id = ?
            LIMIT 1
        ''', (str(link_id),))
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def update_recovery_payment_link_status(link_id: str, status: str, conn=None) -> bool:
    """
    Update payment link status (e.g. PAID, EXPIRED).
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            UPDATE recovery_payment_links
            SET status = ?
            WHERE razorpay_payment_link_id = ?
        ''', (str(status), str(link_id)))
        if should_close:
            db.commit()
        return cursor.rowcount > 0
    finally:
        if should_close:
            db.close()


# ------------------------------------------------------------------------------
# RecoverAI: Recovery Nudges Helpers
# ------------------------------------------------------------------------------

def record_recovery_nudge(
    attempt_id: int,
    rental_id: int,
    channel: str = 'whatsapp',
    message_type: str = 'payment_recovery',
    recipient_phone: str = None,
    message_body: str = '',
    delivery_status: str = 'SENT',
    conn=None,
) -> int:
    """
    Record an outreach nudge delivery attempt for audit and deduplication.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            INSERT INTO recovery_nudges (
                attempt_id, rental_id, channel, message_type,
                recipient_phone, message_body, delivery_status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            int(attempt_id),
            int(rental_id),
            str(channel),
            str(message_type),
            str(recipient_phone) if recipient_phone else None,
            str(message_body),
            str(delivery_status),
            now_str,
        ))
        row_id = cursor.lastrowid
        if should_close:
            db.commit()
        return row_id
    finally:
        if should_close:
            db.close()


def get_recovery_nudges_by_attempt_id(attempt_id: int, conn=None):
    """
    Retrieve all nudges recorded for a specific payment attempt.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT * FROM recovery_nudges
            WHERE attempt_id = ?
            ORDER BY created_at ASC, id ASC
        ''', (int(attempt_id),))
        return cursor.fetchall()
    finally:
        if should_close:
            db.close()


def has_recovery_nudge_been_sent(attempt_id: int, channel: str = 'whatsapp', conn=None) -> bool:
    """
    Check if a recovery nudge on the specified channel has already been dispatched.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT 1 FROM recovery_nudges
            WHERE attempt_id = ? AND channel = ? AND delivery_status = 'SENT'
            LIMIT 1
        ''', (int(attempt_id), str(channel)))
        return cursor.fetchone() is not None
    finally:
        if should_close:
            db.close()


# ------------------------------------------------------------------------------
# RecoverAI: Recovery Escalations Helpers
# ------------------------------------------------------------------------------

def record_recovery_escalation(
    attempt_id: int,
    rental_id: int,
    amount: float,
    failure_reason: str = None,
    risk_level: str = 'HIGH',
    ai_diagnosis: str = None,
    policy_decision: str = 'ESCALATE',
    recommended_next_step: str = None,
    status: str = 'OPEN',
    notes: str = None,
    conn=None,
) -> int:
    """
    Record an escalation review item for manual operations/merchant handling.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            INSERT INTO recovery_escalations (
                attempt_id, rental_id, amount, failure_reason, risk_level,
                ai_diagnosis, policy_decision, recommended_next_step,
                status, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            int(attempt_id),
            int(rental_id),
            float(amount),
            str(failure_reason) if failure_reason else None,
            str(risk_level),
            str(ai_diagnosis) if ai_diagnosis else None,
            str(policy_decision),
            str(recommended_next_step) if recommended_next_step else None,
            str(status),
            str(notes) if notes else None,
            now_str,
            now_str,
        ))
        row_id = cursor.lastrowid
        if should_close:
            db.commit()
        return row_id
    finally:
        if should_close:
            db.close()


def get_recovery_escalation_by_attempt_id(attempt_id: int, conn=None):
    """
    Retrieve the escalation review item for a payment attempt.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cursor = db.execute('''
            SELECT * FROM recovery_escalations
            WHERE attempt_id = ?
            ORDER BY created_at DESC
            LIMIT 1
        ''', (int(attempt_id),))
        return cursor.fetchone()
    finally:
        if should_close:
            db.close()


def update_recovery_escalation_status(
    escalation_id: int,
    status: str,
    notes: str = None,
    conn=None,
) -> bool:
    """
    Update the status of an escalation review item.
    """
    db, should_close = _resolve_connection(conn)
    try:
        now_str = _current_timestamp()
        cursor = db.execute('''
            UPDATE recovery_escalations
            SET status = ?, notes = COALESCE(?, notes), updated_at = ?
            WHERE id = ?
        ''', (str(status), str(notes) if notes else None, now_str, int(escalation_id)))
        if should_close:
            db.commit()
        return cursor.rowcount > 0
    finally:
        if should_close:
            db.close()


# =====================================================================
# RECOVERAI MERCHANT COMMAND CENTER DATABASE HELPERS
# =====================================================================

def get_recoverai_metrics(conn=None) -> dict:
    """
    Calculate live, un-hardcoded metrics from database records for RecoverAI.
    Separates actual Razorpay-confirmed recovery from demo simulated recovery.
    """
    db, should_close = _resolve_connection(conn)
    try:
        # Core aggregate counts and amounts
        cursor = db.execute('''
            SELECT 
                COUNT(*) as total_attempts,
                SUM(CASE WHEN status IN ('FAILED', 'ABANDONED') THEN 1 ELSE 0 END) as failed_abandoned_count,
                SUM(CASE WHEN status IN ('FAILED', 'ABANDONED') AND recovery_status NOT IN ('RECOVERED', 'STOPPED') THEN amount ELSE 0.0 END) as revenue_at_risk,
                SUM(CASE WHEN recovery_status = 'RECOVERED' AND (is_simulated IS NULL OR is_simulated = 0) THEN amount ELSE 0.0 END) as revenue_recovered,
                SUM(CASE WHEN recovery_status = 'RECOVERED' AND is_simulated = 1 THEN amount ELSE 0.0 END) as revenue_simulated_recovered,
                SUM(CASE WHEN recovery_status = 'RECOVERED' AND (is_simulated IS NULL OR is_simulated = 0) THEN 1 ELSE 0 END) as cases_recovered,
                SUM(CASE WHEN recovery_status = 'RECOVERED' AND is_simulated = 1 THEN 1 ELSE 0 END) as cases_simulated_recovered,
                SUM(CASE WHEN recovery_status = 'ESCALATED' THEN 1 ELSE 0 END) as cases_escalated,
                SUM(CASE WHEN recovery_status = 'STOPPED' THEN 1 ELSE 0 END) as cases_stopped,
                SUM(CASE WHEN recovery_status IN ('PENDING', 'ACTION_SELECTED', 'ACTIONED') THEN 1 ELSE 0 END) as cases_active
            FROM payment_attempts
        ''')
        row = cursor.fetchone()
        data = dict(row) if row else {}

        failed_count = int(data.get('failed_abandoned_count') or 0)
        recovered_count = int(data.get('cases_recovered') or 0)
        recovery_rate = round((recovered_count / failed_count * 100.0), 1) if failed_count > 0 else 0.0

        # Funnel stage counts
        # 1. Detected: all failed / abandoned attempts
        # 2. Diagnosed: attempts with an AI diagnosis entry
        cur_diag = db.execute('SELECT COUNT(DISTINCT attempt_id) as c FROM recovery_diagnoses')
        diag_row = cur_diag.fetchone()
        diagnosed_count = int(diag_row['c'] if diag_row else 0)

        # 3. Policy evaluated: attempts with evaluated status
        cur_pol = db.execute("SELECT COUNT(*) as c FROM payment_attempts WHERE recovery_status NOT IN ('NOT_ELIGIBLE', 'PENDING')")
        pol_row = cur_pol.fetchone()
        policy_count = int(pol_row['c'] if pol_row else 0)

        # 4. Actioned: attempts where recovery action was executed
        cur_act = db.execute("SELECT COUNT(*) as c FROM payment_attempts WHERE recovery_status IN ('ACTIONED', 'RECOVERED')")
        act_row = cur_act.fetchone()
        actioned_count = int(act_row['c'] if act_row else 0)

        funnel = {
            'detected': failed_count,
            'diagnosed': diagnosed_count,
            'policy_evaluated': policy_count,
            'actioned': actioned_count,
            'recovered': recovered_count,
            'escalated': int(data.get('cases_escalated') or 0),
            'stopped': int(data.get('cases_stopped') or 0),
        }

        # Breakdown by failure category
        cur_cats = db.execute('''
            SELECT 
                COALESCE(rd.failure_category, 'UNKNOWN') as category,
                COUNT(*) as count,
                SUM(pa.amount) as total_amount,
                SUM(CASE WHEN pa.recovery_status = 'RECOVERED' THEN 1 ELSE 0 END) as recovered_count,
                SUM(CASE WHEN pa.recovery_status = 'RECOVERED' THEN pa.amount ELSE 0.0 END) as recovered_amount
            FROM payment_attempts pa
            LEFT JOIN (
                SELECT attempt_id, failure_category
                FROM recovery_diagnoses
                GROUP BY attempt_id
                HAVING id = MAX(id)
            ) rd ON pa.id = rd.attempt_id
            WHERE pa.status IN ('FAILED', 'ABANDONED')
            GROUP BY COALESCE(rd.failure_category, 'UNKNOWN')
        ''')
        categories_breakdown = [
            {
                'category': r['category'],
                'count': int(r['count'] or 0),
                'total_amount': float(r['total_amount'] or 0.0),
                'recovered_count': int(r['recovered_count'] or 0),
                'recovered_amount': float(r['recovered_amount'] or 0.0),
            }
            for r in cur_cats.fetchall()
        ]

        return {
            'revenue_at_risk': float(data.get('revenue_at_risk') or 0.0),
            'revenue_recovered': float(data.get('revenue_recovered') or 0.0),
            'revenue_simulated_recovered': float(data.get('revenue_simulated_recovered') or 0.0),
            'recovery_rate': recovery_rate,
            'total_failed_abandoned': failed_count,
            'cases_recovered': recovered_count,
            'cases_simulated_recovered': int(data.get('cases_simulated_recovered') or 0),
            'cases_escalated': int(data.get('cases_escalated') or 0),
            'cases_stopped': int(data.get('cases_stopped') or 0),
            'cases_active': int(data.get('cases_active') or 0),
            'funnel': funnel,
            'categories_breakdown': categories_breakdown,
        }
    finally:
        if should_close:
            db.close()


def get_recoverai_cases(
    status: str = None,
    recovery_status: str = None,
    category: str = None,
    action: str = None,
    risk: str = None,
    min_amount: float = None,
    max_amount: float = None,
    search: str = None,
    funnel_stage: str = None,
    limit: int = 50,
    offset: int = 0,
    conn=None
) -> tuple:
    """
    Search and filter payment recovery cases with rental and customer metadata.
    Returns (list_of_cases, total_count).
    """
    db, should_close = _resolve_connection(conn)
    try:
        where_clauses = ["pa.status IN ('FAILED', 'ABANDONED', 'PAID')"]
        params = []

        if status:
            where_clauses.append("pa.status = ?")
            params.append(status.strip())

        if recovery_status:
            where_clauses.append("pa.recovery_status = ?")
            params.append(recovery_status.strip())

        if action:
            where_clauses.append("pa.recovery_action = ?")
            params.append(action.strip())

        if risk:
            where_clauses.append("pa.risk_level = ?")
            params.append(risk.strip())

        if min_amount is not None:
            where_clauses.append("pa.amount >= ?")
            params.append(float(min_amount))

        if max_amount is not None:
            where_clauses.append("pa.amount <= ?")
            params.append(float(max_amount))

        if category:
            where_clauses.append("rd.failure_category = ?")
            params.append(category.strip())

        if funnel_stage:
            fs = funnel_stage.lower().strip()
            if fs == "detected":
                where_clauses.append("pa.status IN ('FAILED', 'ABANDONED')")
            elif fs == "diagnosed":
                where_clauses.append("rd.id IS NOT NULL")
            elif fs == "policy_evaluated":
                where_clauses.append("pa.recovery_status NOT IN ('NOT_ELIGIBLE', 'PENDING')")
            elif fs == "actioned":
                where_clauses.append("pa.recovery_status IN ('ACTIONED', 'RECOVERED')")
            elif fs == "recovered":
                where_clauses.append("pa.recovery_status = 'RECOVERED'")
            elif fs == "escalated":
                where_clauses.append("pa.recovery_status = 'ESCALATED'")
            elif fs == "stopped":
                where_clauses.append("pa.recovery_status = 'STOPPED'")

        if search:
            search_like = f"%{search.strip()}%"
            where_clauses.append("""
                (CAST(pa.id AS TEXT) LIKE ? OR
                 CAST(pa.rental_id AS TEXT) LIKE ? OR
                 pa.razorpay_order_id LIKE ? OR
                 pa.failure_code LIKE ? OR
                 pa.failure_reason LIKE ? OR
                 l.title LIKE ? OR
                 u.name LIKE ?)
            """)
            params.extend([search_like] * 7)

        where_sql = f"WHERE {' AND '.join(where_clauses)}"

        count_sql = f'''
            SELECT COUNT(*) as total
            FROM payment_attempts pa
            LEFT JOIN rentals r ON pa.rental_id = r.id
            LEFT JOIN listings l ON r.listing_id = l.id
            LEFT JOIN users u ON r.user_id = u.id
            LEFT JOIN (
                SELECT attempt_id, failure_category, diagnosis, id
                FROM recovery_diagnoses
                GROUP BY attempt_id
                HAVING id = MAX(id)
            ) rd ON pa.id = rd.attempt_id
            {where_sql}
        '''
        total_count = db.execute(count_sql, params).fetchone()['total']

        query_sql = f'''
            SELECT 
                pa.id as attempt_id,
                pa.rental_id,
                pa.razorpay_order_id,
                pa.razorpay_payment_id,
                pa.amount,
                pa.currency,
                pa.status,
                pa.failure_code,
                pa.failure_reason,
                pa.failure_source,
                pa.attempt_number,
                pa.parent_attempt_id,
                pa.recovery_status,
                pa.recovery_action,
                pa.recovery_reason,
                pa.risk_level,
                pa.expected_recovery_value,
                pa.is_simulated,
                pa.created_at,
                pa.updated_at,
                pa.resolved_at,
                l.title as listing_title,
                l.equipment_name,
                r.start_date,
                r.end_date,
                r.status as rental_status,
                u.name as customer_name,
                u.phone as customer_phone,
                rd.failure_category,
                rd.diagnosis as ai_diagnosis
            FROM payment_attempts pa
            LEFT JOIN rentals r ON pa.rental_id = r.id
            LEFT JOIN listings l ON r.listing_id = l.id
            LEFT JOIN users u ON r.user_id = u.id
            LEFT JOIN (
                SELECT attempt_id, failure_category, diagnosis, id
                FROM recovery_diagnoses
                GROUP BY attempt_id
                HAVING id = MAX(id)
            ) rd ON pa.id = rd.attempt_id
            {where_sql}
            ORDER BY pa.created_at DESC, pa.id DESC
            LIMIT ? OFFSET ?
        '''
        paginated_params = list(params) + [int(limit), int(offset)]
        cursor = db.execute(query_sql, paginated_params)
        cases = [dict(r) for r in cursor.fetchall()]

        return cases, total_count
    finally:
        if should_close:
            db.close()


def get_recoverai_case_detail(attempt_id: int, conn=None) -> dict:
    """
    Retrieve deep inspection data for the "Why Did It Do That?" case view.
    Includes transaction, failure, AI diagnosis, policy decision, bounded execution, and audit trail.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cur_att = db.execute('''
            SELECT 
                pa.*,
                r.id as rental_id_val,
                r.start_date,
                r.end_date,
                r.days,
                r.total_amount as rental_amount,
                r.status as rental_status,
                r.renter_address,
                r.location_of_use,
                l.id as listing_id,
                l.title as listing_title,
                l.equipment_name,
                l.category as equipment_category,
                l.price as listing_price,
                u.id as customer_id,
                u.name as customer_name,
                u.email as customer_email,
                u.phone as customer_phone
            FROM payment_attempts pa
            LEFT JOIN rentals r ON pa.rental_id = r.id
            LEFT JOIN listings l ON r.listing_id = l.id
            LEFT JOIN users u ON r.user_id = u.id
            WHERE pa.id = ?
        ''', (int(attempt_id),))
        row = cur_att.fetchone()
        if not row:
            return None

        att_dict = dict(row)

        # AI Diagnosis record
        cur_diag = db.execute('''
            SELECT * FROM recovery_diagnoses
            WHERE attempt_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
        ''', (int(attempt_id),))
        diag_row = cur_diag.fetchone()
        ai_diagnosis = dict(diag_row) if diag_row else None

        # Payment Link details
        cur_plink = db.execute('''
            SELECT * FROM recovery_payment_links
            WHERE attempt_id = ?
            ORDER BY created_at DESC
            LIMIT 1
        ''', (int(attempt_id),))
        plink_row = cur_plink.fetchone()
        payment_link = dict(plink_row) if plink_row else None

        # WhatsApp Nudges
        cur_nudges = db.execute('''
            SELECT * FROM recovery_nudges
            WHERE attempt_id = ?
            ORDER BY created_at ASC
        ''', (int(attempt_id),))
        nudges = [dict(n) for n in cur_nudges.fetchall()]

        # Escalation details
        cur_esc = db.execute('''
            SELECT * FROM recovery_escalations
            WHERE attempt_id = ?
            ORDER BY created_at DESC
            LIMIT 1
        ''', (int(attempt_id),))
        esc_row = cur_esc.fetchone()
        escalation = dict(esc_row) if esc_row else None

        # Attempt lineage (parent or children)
        parent_attempt = None
        if att_dict.get('parent_attempt_id'):
            cur_parent = db.execute('SELECT id, attempt_number, razorpay_order_id, status, failure_code FROM payment_attempts WHERE id = ?', (int(att_dict['parent_attempt_id']),))
            p_row = cur_parent.fetchone()
            if p_row:
                parent_attempt = dict(p_row)

        cur_children = db.execute('SELECT id, attempt_number, razorpay_order_id, status, recovery_status, created_at FROM payment_attempts WHERE parent_attempt_id = ? ORDER BY attempt_number ASC', (int(attempt_id),))
        child_attempts = [dict(c) for c in cur_children.fetchall()]

        # Full immutable audit trail
        cur_audit = db.execute('''
            SELECT * FROM recovery_audit_events
            WHERE attempt_id = ?
            ORDER BY id ASC
        ''', (int(attempt_id),))
        audit_trail = [dict(a) for a in cur_audit.fetchall()]

        return {
            'attempt': att_dict,
            'ai_diagnosis': ai_diagnosis,
            'payment_link': payment_link,
            'nudges': nudges,
            'escalation': escalation,
            'parent_attempt': parent_attempt,
            'child_attempts': child_attempts,
            'audit_trail': audit_trail,
        }
    finally:
        if should_close:
            db.close()


def get_recoverai_escalations(status: str = None, conn=None) -> list:
    """
    Retrieve merchant review items from recovery_escalations.
    """
    db, should_close = _resolve_connection(conn)
    try:
        where_sql = ""
        params = []
        if status:
            where_sql = "WHERE e.status = ?"
            params.append(status.strip())

        cur = db.execute(f'''
            SELECT 
                e.*,
                pa.razorpay_order_id,
                pa.failure_code,
                l.title as listing_title,
                u.name as customer_name,
                u.phone as customer_phone
            FROM recovery_escalations e
            LEFT JOIN payment_attempts pa ON e.attempt_id = pa.id
            LEFT JOIN rentals r ON e.rental_id = r.id
            LEFT JOIN listings l ON r.listing_id = l.id
            LEFT JOIN users u ON r.user_id = u.id
            {where_sql}
            ORDER BY e.created_at DESC
        ''', params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        if should_close:
            db.close()


def get_pending_recovery_attempts(limit: int = 10, conn=None) -> list:
    """
    Find pending recovery attempts eligible for processing.
    """
    db, should_close = _resolve_connection(conn)
    try:
        cur = db.execute('''
            SELECT id, rental_id, amount, failure_code, failure_reason, status, attempt_number
            FROM payment_attempts
            WHERE recovery_status = 'PENDING'
              AND status IN ('FAILED', 'ABANDONED')
            ORDER BY created_at ASC
            LIMIT ?
        ''', (int(limit),))
        return [dict(r) for r in cur.fetchall()]
    finally:
        if should_close:
            db.close()


def simulate_recovery_completion(attempt_id: int, conn=None) -> dict:
    """
    Simulate a customer completing an actioned payment in Demo / Test Mode.
    Flagged clearly with is_simulated=1 so it is strictly separated from real Razorpay revenue.
    """
    from backend.features.recoverai.audit import record_audit
    from backend.features.recoverai.schemas import AuditEventType, AuditActor

    db, should_close = _resolve_connection(conn)
    try:
        att_row = db.execute('SELECT * FROM payment_attempts WHERE id = ?', (int(attempt_id),)).fetchone()
        if not att_row:
            return {'success': False, 'error': f'Payment attempt #{attempt_id} not found'}

        att = dict(att_row)
        now_str = _current_timestamp()

        # Update payment attempt state with simulated marker
        db.execute('''
            UPDATE payment_attempts
            SET status = 'PAID',
                recovery_status = 'RECOVERED',
                is_simulated = 1,
                resolved_at = ?,
                updated_at = ?
            WHERE id = ?
        ''', (now_str, now_str, int(attempt_id)))

        # Update payment link status if exists
        db.execute('''
            UPDATE recovery_payment_links
            SET status = 'PAID'
            WHERE attempt_id = ?
        ''', (int(attempt_id),))

        # Record audit event
        record_audit(
            attempt_id=int(attempt_id),
            rental_id=int(att.get('rental_id') or 0),
            event_type=AuditEventType.RECOVERED,
            actor=AuditActor.MERCHANT,
            action='SIMULATE_CUSTOMER_PAYMENT',
            reason='Demo Mode: Customer simulated completion of recovery payment.',
            policy_version='DEMO_SIMULATION_V1',
            metadata={'is_simulated': True, 'amount': att.get('amount')},
            conn=db,
        )

        if should_close:
            db.commit()

        return {
            'success': True,
            'attempt_id': int(attempt_id),
            'amount': float(att.get('amount') or 0.0),
            'recovery_status': 'RECOVERED',
            'is_simulated': True,
            'message': f'Attempt #{attempt_id} marked RECOVERED (Simulated Demo Outcome)',
        }
    finally:
        if should_close:
            db.close()


def seed_demo_recovery_cases(conn=None) -> list:
    """
    Seeds a representative set of 5 payment failure scenarios for live operator testing.
    Marked with is_demo=1 to allow safe, idempotent reset without affecting production data.
    """
    db, should_close = _resolve_connection(conn)
    try:
        # Ensure rental and listing exist
        rental_row = db.execute('SELECT id FROM rentals LIMIT 1').fetchone()
        rental_id = rental_row['id'] if rental_row else 1

        now_ts = int(datetime.now(timezone.utc).timestamp())
        scenarios = [
            {
                'amount': 3200.0,
                'status': 'FAILED',
                'failure_code': 'gateway_timeout',
                'failure_reason': 'Bank server connection timed out during 3DS OTP handoff',
                'failure_source': 'gateway',
                'attempt_number': 1,
                'recovery_status': 'PENDING',
                'order_id': f'order_demo_timeout_{now_ts}',
            },
            {
                'amount': 4500.0,
                'status': 'FAILED',
                'failure_code': 'card_declined',
                'failure_reason': 'Card declined: Expired payment instrument on file',
                'failure_source': 'card',
                'attempt_number': 1,
                'recovery_status': 'PENDING',
                'order_id': f'order_demo_card_{now_ts}',
            },
            {
                'amount': 2800.0,
                'status': 'FAILED',
                'failure_code': 'insufficient_funds',
                'failure_reason': 'Account balance low; transaction declined by customer bank',
                'failure_source': 'bank',
                'attempt_number': 1,
                'recovery_status': 'PENDING',
                'order_id': f'order_demo_funds_{now_ts}',
            },
            {
                'amount': 8500.0,
                'status': 'FAILED',
                'failure_code': 'fraud_suspected',
                'failure_reason': 'Transaction flagged by network fraud risk algorithm',
                'failure_source': 'gateway',
                'attempt_number': 1,
                'recovery_status': 'PENDING',
                'order_id': f'order_demo_fraud_{now_ts}',
            },
            {
                'amount': 25.0,
                'status': 'FAILED',
                'failure_code': 'user_abandoned',
                'failure_reason': 'Customer dismissed modal before completing checkout',
                'failure_source': 'customer',
                'attempt_number': 1,
                'recovery_status': 'PENDING',
                'order_id': f'order_demo_abandon_{now_ts}',
            }
        ]

        created_ids = []
        for s in scenarios:
            aid = create_payment_attempt(
                rental_id=rental_id,
                amount=s['amount'],
                razorpay_order_id=s['order_id'],
                status=s['status'],
                failure_code=s['failure_code'],
                failure_reason=s['failure_reason'],
                failure_source=s['failure_source'],
                attempt_number=s['attempt_number'],
                recovery_status=s['recovery_status'],
                is_demo=1,
                conn=db,
            )
            created_ids.append(aid)

        if should_close:
            db.commit()
        return created_ids
    finally:
        if should_close:
            db.close()


def reset_demo_recovery_cases(conn=None) -> int:
    """
    Safely and idempotently removes demo-seeded records and their dependent recovery data.
    NEVER touches organic merchant/payment records (is_demo=0).
    Returns the count of deleted demo payment attempts.
    """
    db, should_close = _resolve_connection(conn)
    try:
        # Identify all demo attempts and any retry children spawned from them
        cur = db.execute('''
            WITH RECURSIVE demo_tree(id) AS (
                SELECT id FROM payment_attempts WHERE is_demo = 1
                UNION
                SELECT pa.id FROM payment_attempts pa
                JOIN demo_tree dt ON pa.parent_attempt_id = dt.id
            )
            SELECT id FROM demo_tree
        ''')
        demo_ids = [r['id'] for r in cur.fetchall()]
        if not demo_ids:
            return 0

        placeholders = ','.join('?' * len(demo_ids))

        # Delete dependent records first to maintain relational consistency
        db.execute(f'DELETE FROM recovery_diagnoses WHERE attempt_id IN ({placeholders})', demo_ids)
        db.execute(f'DELETE FROM recovery_payment_links WHERE attempt_id IN ({placeholders})', demo_ids)
        db.execute(f'DELETE FROM recovery_nudges WHERE attempt_id IN ({placeholders})', demo_ids)
        db.execute(f'DELETE FROM recovery_escalations WHERE attempt_id IN ({placeholders})', demo_ids)
        db.execute(f'DELETE FROM recovery_audit_events WHERE attempt_id IN ({placeholders})', demo_ids)

        # Delete the demo payment attempts themselves
        cur_del = db.execute(f'DELETE FROM payment_attempts WHERE id IN ({placeholders})', demo_ids)
        deleted_count = cur_del.rowcount

        if should_close:
            db.commit()
        return deleted_count
    finally:
        if should_close:
            db.close()





