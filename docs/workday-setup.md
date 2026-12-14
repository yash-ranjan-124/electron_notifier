# Connecting Workday

[← Docs](README.md) · [Project page](../README.md)

For the Workday administrator of an organization that uses Event Notifier. You create one read-only report and one API client, then pass five values to your Event Notifier admin.

Event Notifier only reads. It never writes to Workday.

> These steps follow published guides for Workday report integrations. They have been tested with this project's mock server, not yet with a real Workday tenant. Task names can differ between Workday versions.

```mermaid
flowchart LR
  A[1 · Integration user] --> B[2 · Report] --> C[3 · API client] --> D[4 · Connect]
```

## 1. Create an integration user

1. Run **Create Integration System User**. Clear the option that allows UI sessions.
2. Create an **Integration System Security Group (Unconstrained)** and add the user.
3. Give the group *Get* access to the domains that hold the fields below, for example worker data, work contact information, and skills.
4. Run **Activate Pending Security Policy Changes**.

## 2. Create the report

Create a custom report of type **Advanced** that returns one row per worker. On the **Advanced** tab, select **Enable As Web Service**. On the **Share** tab, share it with the integration user.

Use these exact column names as the **Column Heading Override XML Alias**:

| Column | Required | Content |
|---|---|---|
| `Worker_ID` | Yes | An ID that never changes |
| `Email` | Yes | Work email, unique per worker |
| `Full_Name` | Yes | Preferred name |
| `Active_Status` | Yes | `1` or `0` |
| `Department`, `Location`, `Job_Title` | No | Text |
| `Skills`, `Interests`, `Groups` | No | Several values, as a multi-instance field or text separated by `;` |
| `Time_Zone` | No | An IANA name such as `Asia/Kolkata`. Other formats are ignored |
| `Locale` | No | For example `en_IN` |

Leave out anything Event Notifier does not need. Do not add sensitive fields such as date of birth, gender or pay.

**People who leave.** Include recently terminated workers with `Active_Status` set to `0`, or leave them out of the report. Both deactivate them at the next full sync. If a fifth or more of your people disappear at once, they are kept until an admin confirms the removal.

**Daily changes (optional).** Add a date and time prompt with the XML alias `Updated_Since`, and filter for workers changed on or after it. It must be optional, because full syncs do not send it. Without this prompt, Event Notifier syncs weekly.

## 3. Register the API client

1. Run **Register API Client for Integrations**.
2. Select **Non-Expiring Refresh Tokens** and the **System** functional area.
3. Copy the **Client ID** and **Client Secret**. Workday shows the secret once.
4. From the client's related actions, choose **Manage Refresh Tokens for Integrations**, select the integration user and generate a token.

Use this client only for Event Notifier. Generating a new refresh token stops the old one from working.

## 4. Connect

In Event Notifier, an admin opens **Workday** and enters:

| Field | Where to find it |
|---|---|
| Token address | **View API Clients**, *Token Endpoint* |
| Report address | The report's related actions, **Web Service → View URLs**, *JSON* |
| Client ID, client secret, refresh token | Step 3 |

Save, then choose **Test saved connection**. The first sync starts by itself within a minute.

Addresses must use https on `workday.com` or `myworkday.com`. The client secret and refresh token are stored encrypted and are never shown again.

## Problems

| Message | What to check |
|---|---|
| Workday rejected the credentials | Client ID, secret and refresh token. A newer refresh token may have replaced yours |
| The integration user may not run the report | The report's **Share** tab and the security group's domains |
| The report lacks required columns | The XML aliases. They are case-sensitive |
| The report has no rows | The report's filters, run as the integration user |
| Another worker uses this email | Two active workers share an address |
