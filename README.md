# Pause

## 1. Install and use Pause on Windows

1. Download [PauseSetup.exe](installer/PauseSetup.exe) and run it on 64-bit Windows with Microsoft Edge installed.
2. Open **Pause** from the Start menu or desktop shortcut. Select **Sign up** and follow the setup screens to add your profile, hobbies, and commitments.
3. Open **Settings** whenever you want to change your information, add constraints or preferences, or adjust your daily cutoff.
4. In **Schedule**, edit and save the example schedule or generate your own with AI. Then open **Weekly Plan** to create your plan from the saved schedule.
5. Open **Today’s Focus** and click **Create to-do from weekly plan**. You can check off, edit, delete, or add tasks. Creating the list uses the saved weekly plan and requires no Gemini key.
6. In **Deadlines**, add a project manually or sync Google Classroom. Configure Gemini and Classroom below before using their respective features.

## 2. Run from source without the installer

Install Node.js 22 and Python 3.13, and make sure `node`, `npm`, and `python` are available in your terminal. From the repository root, run these commands in PowerShell:

```powershell
cd frontend
npm install
npm run build
cd ../backend
python -m pip install -r requirements.txt
npm install
npm start
```

Open [http://localhost:5001](http://localhost:5001) and follow the same signup and usage steps above. On later runs, start the app with `npm start` from `backend`. If you change the frontend code, run `npm run build` again from `frontend`.

## 3. Configure Gemini and Google Classroom

### Gemini

1. Sign in to [Google AI Studio](https://aistudio.google.com/apikey) and copy an existing API key or select **Create API key**.
2. For the installed app, press **Win + R**, enter `%LOCALAPPDATA%\Pause`, and open `.env` in Notepad. For the source version, create or open `backend/.env`. You can copy `backend/.env.example` to get started.
3. Save this line with your actual key, then restart Pause or the source backend.

   ```dotenv
   GEMINI_API_KEY=your_api_key_here
   ```

### Google Classroom

1. In [Google Cloud Console](https://console.cloud.google.com/), create or select a project. Enable **Google Classroom API** and **Google Drive API**. Drive access lets Pause read assignment attachments.
2. Set up the OAuth consent screen in **Google Auth platform**. If the app is set to **External** and **Testing**, add the Google account you use for Classroom under **Audience → Test users**.
3. Under **Clients**, create an OAuth client with application type **Desktop app**. Download the JSON file and rename it to `credentials.json`. See Google's [Classroom OAuth setup steps](https://developers.google.com/workspace/classroom/quickstart/python) if you need help finding these settings.
4. Save `credentials.json` in `%LOCALAPPDATA%\Pause` for the installed app, or in `backend/` when running from source.
5. In Pause, open **Deadlines → Sync Google Classroom**. In the browser window that opens, sign in with your Classroom account and grant access. Use the same button to sync again later.
