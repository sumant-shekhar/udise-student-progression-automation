# Login flow — Walkthrough

---

## `login(page)` — Getting into UDISE+

The app opens the login page, fills your username and password, and waits while you complete the CAPTCHA and sign in manually.

---

### what actually happens here

**1. Browser pops open and goes to the login page**

coolest part? you don't do anything. the script just opens the browser window and navigates to `https://sdms.udiseplus.gov.in/p0/v1/login?state-id=110` on its own. just sit back and watch it happen lol

**2. types your username**

script finds that username field (the one with `id="username-field"`) and types in the username. it's using this helper function that waits for the field to actually show up before typing, so it won't rage-type into nothing if the page is being slow

**3. types your password**

same deal but for the password field (`id="password-field"`)

**4. Complete CAPTCHA and sign in manually**

The app does not inspect, recognize, or enter CAPTCHA text. Enter it in the browser and click **Sign In** yourself.

**5. Confirm the login**

Press Enter in the terminal only after the login page has closed and the dashboard is open. When prompted, navigate to the selected student's General Profile form before continuing.

---

### Troubleshooting

If login fails, correct the displayed error or CAPTCHA in the browser and sign in before pressing Enter.

**page has an error / won't load / shows something weird**

Do not press Enter yet. Correct the CAPTCHA or login issue, sign in, and wait for the dashboard before continuing.

**wait the username/password is wrong**

The app reads `USERNAME` and `PASSWORD` from the local `login_cred.py` file.

**browser just closed for no reason**

yeah the script crashed before it got to the waiting part. check your terminal for an error message. probably something broke in the login page structure (like they changed the HTML IDs or something dumb happened)

---