# SportSphere — Amazon DynamoDB Entity-Relationship Diagram & Schema

This document defines the NoSQL data model for **SportSphere** stored in **Amazon DynamoDB** using **On-Demand (`PAY_PER_REQUEST`)** billing mode.

---

## 1. Entity-Relationship Diagram (Mermaid.js)

```mermaid
erDiagram
    SPORTSPHERE_USERS {
        string user_id PK "Partition Key (e.g., usr_a1b2c3d4e5f6)"
        string name "Full display name"
        string email "Unique lowercase email (GSI: email-index)"
        string password_hash "Werkzeug salted password hash"
        string role "attendee | organizer | admin"
        string created_at "ISO-8601 UTC timestamp"
    }

    SPORTSPHERE_EVENTS {
        string event_id PK "Partition Key (e.g., evt_football_001)"
        string title "Event name / matchup headline"
        string sport_type "Football | Basketball | Cricket | ..."
        string date "ISO-8601 event datetime (YYYY-MM-DDTHH:MM)"
        string venue "Stadium or arena location"
        number total_seats "Total seat capacity (integer >= 1)"
        number available_seats "Real-time remaining seats (atomic)"
        number price "Ticket unit price (Decimal, 2 dp)"
        string organizer_id FK "References user_id (GSI: organizer_id-index)"
        string description "Optional match highlights & info"
        string created_at "ISO-8601 UTC timestamp"
        string updated_at "ISO-8601 UTC timestamp (optional)"
    }

    SPORTSPHERE_BOOKINGS {
        string booking_id PK "Partition Key (e.g., bkg_9f8e7d6c5b4a)"
        string user_id FK "References user_id (GSI: user_id-index)"
        string event_id FK "References event_id (GSI: event_id-index)"
        number tickets_count "Number of tickets booked (integer >= 1)"
        number total_amount "Server-computed total (Decimal)"
        string booking_status "CONFIRMED | CANCELLED"
        string timestamp "ISO-8601 UTC booking time"
        string cancelled_at "ISO-8601 UTC cancellation time (optional)"
    }

    SPORTSPHERE_USERS ||--o{ SPORTSPHERE_EVENTS : "organizes (organizer_id)"
    SPORTSPHERE_USERS ||--o{ SPORTSPHERE_BOOKINGS : "places (user_id)"
    SPORTSPHERE_EVENTS ||--o{ SPORTSPHERE_BOOKINGS : "receives (event_id)"
```

> **Note on NoSQL Relationships:** Amazon DynamoDB does not enforce foreign-key constraints natively. Logical relationships (`organizer_id`, `user_id`, `event_id`) are maintained at the application layer in `db.py` and indexed via Global Secondary Indexes (GSIs) for efficient lookups.

---

## 2. Table Specifications

### 2.1 `SportSphere_Users`
Stores authentication records and RBAC role assignments for Attendees, Organizers, and Administrators.

| Attribute | DynamoDB Type | Key / Index | Description |
| --- | --- | --- | --- |
| `user_id` | `S` (String) | **Partition Key (PK)** | Unique user identifier (`usr_<hex>`). |
| `name` | `S` (String) | — | User's display name. |
| `email` | `S` (String) | **GSI PK (`email-index`)** | Normalized lowercase email used for login and uniqueness checks. |
| `password_hash` | `S` (String) | — | Salted hash generated via `werkzeug.security.generate_password_hash`. Plaintext passwords are never stored. |
| `role` | `S` (String) | — | Role enum: `attendee`, `organizer`, or `admin`. |
| `created_at` | `S` (String) | — | Account creation timestamp in UTC ISO-8601 format. |

- **Global Secondary Index:** `email-index` (Partition Key: `email`, Projection: `ALL`).

---

### 2.2 `SportSphere_Events`
Stores upcoming sports events and live seat inventory.

| Attribute | DynamoDB Type | Key / Index | Description |
| --- | --- | --- | --- |
| `event_id` | `S` (String) | **Partition Key (PK)** | Unique event identifier (`evt_<hex>`). |
| `title` | `S` (String) | — | Event headline shown on catalog cards and SNS alerts. |
| `sport_type` | `S` (String) | — | Sport category (e.g., `Football`, `Basketball`, `Cricket`). |
| `date` | `S` (String) | — | Scheduled date/time (`YYYY-MM-DDTHH:MM`). |
| `venue` | `S` (String) | — | Stadium or venue name/location. |
| `total_seats` | `N` (Number) | — | Total stadium seat allocation for this event. |
| `available_seats` | `N` (Number) | — | Real-time remaining bookable seats, updated transactionally. |
| `price` | `N` (Number) | — | Ticket unit price stored as `Decimal` (2 decimal places). |
| `organizer_id` | `S` (String) | **GSI PK (`organizer_id-index`)** | `user_id` of the organizer who created the event. |
| `description` | `S` (String) | — | Optional summary of event details and fan info. |
| `created_at` | `S` (String) | — | Creation timestamp in UTC ISO-8601 format. |
| `updated_at` | `S` (String) | — | Last update timestamp (present after edits). |

- **Global Secondary Index:** `organizer_id-index` (Partition Key: `organizer_id`, Projection: `ALL`).

---

### 2.3 `SportSphere_Bookings`
Records every ticket order and cancellation audit state.

| Attribute | DynamoDB Type | Key / Index | Description |
| --- | --- | --- | --- |
| `booking_id` | `S` (String) | **Partition Key (PK)** | Unique order/receipt ID (`bkg_<hex>`). |
| `user_id` | `S` (String) | **GSI PK (`user_id-index`)** | `user_id` of the attendee who placed the booking. |
| `event_id` | `S` (String) | **GSI PK (`event_id-index`)** | `event_id` of the booked sports event. |
| `tickets_count` | `N` (Number) | — | Quantity of tickets purchased (`>= 1`). |
| `total_amount` | `N` (Number) | — | Server-side computed total (`price * tickets_count`). |
| `booking_status` | `S` (String) | — | `CONFIRMED` or `CANCELLED`. |
| `timestamp` | `S` (String) | — | Booking creation timestamp in UTC ISO-8601 format. |
| `cancelled_at` | `S` (String) | — | Cancellation timestamp (only set when cancelled). |

- **Global Secondary Indexes:**
  - `user_id-index` (Partition Key: `user_id`, Projection: `ALL`)
  - `event_id-index` (Partition Key: `event_id`, Projection: `ALL`)

---

## 3. Core Access Patterns

| Access Pattern | Table / Index | DynamoDB API |
| --- | --- | --- |
| Fetch user profile by ID | `SportSphere_Users` | `GetItem` (`user_id`) |
| Authenticate user by email | `SportSphere_Users` / `email-index` | `Query` (`email`) |
| List all upcoming events | `SportSphere_Events` | `Scan` (filtered & sorted in app) |
| List events by organizer | `SportSphere_Events` / `organizer_id-index` | `Query` (`organizer_id`) |
| Fetch single event details | `SportSphere_Events` | `GetItem` (`event_id`) |
| Book tickets atomically | `SportSphere_Events` + `SportSphere_Bookings` | `TransactWriteItems` (conditional `Update` + `Put`) |
| Cancel booking atomically | `SportSphere_Bookings` + `SportSphere_Events` | `TransactWriteItems` (conditional `Update` + `Update`) |
| View attendee booking history | `SportSphere_Bookings` / `user_id-index` | `Query` (`user_id`) |
| View event ticket sales | `SportSphere_Bookings` / `event_id-index` | `Query` (`event_id`) |
| Admin full oversight | All 3 tables | `Scan` |

> **Resilience Note:** If a GSI has not been provisioned yet in an existing table, `db.py` falls back cleanly to a filtered `Scan` rather than crashing. Running `python db_init.py` provisions all tables and GSIs automatically.

---

## 4. Atomicity & Oversell Prevention

SportSphere prevents race conditions when two fans attempt to buy the last tickets simultaneously by using **`TransactWriteItems`**:

1. **Conditional Seat Decrement (`SportSphere_Events`):**
   - `UpdateExpression`: `SET available_seats = available_seats - :qty`
   - `ConditionExpression`: `attribute_exists(event_id) AND available_seats >= :qty`
2. **Immutable Booking Insert (`SportSphere_Bookings`):**
   - `ConditionExpression`: `attribute_not_exists(booking_id)`

If the remaining seat count drops below `:qty`, DynamoDB aborts the entire transaction atomically (`TransactionCanceledException`). No phantom booking is saved, no negative seat count can occur, and the user receives a friendly availability warning.

Likewise, **ticket cancellation** runs inside a `TransactWriteItems` call requiring `booking_status = 'CONFIRMED'`, ensuring double-cancellation can never inflate `available_seats`.
