# Discord message deleter

Deletes your own messages in the servers, channels and DMs you tick. One Python file, no packages to install.

![The window](screenshot.png)

**There is no undo.** Automating a user account is also against Discord's terms, and they can ban you for it.

## Run it

You need Python 3.9 or newer.

**Windows:** install Python from [python.org](https://www.python.org/downloads/), download `delete_messages.py` and double-click it.

**Linux:** install Tkinter first (Arch: `sudo pacman -S tk`, Ubuntu/Debian: `sudo apt install python3-tk`), then:

```
python3 delete_messages.py
```

## Get your token

1. Open [discord.com/app](https://discord.com/app) in your browser and log in. The desktop app won't work for this.
2. Press `F12` (or right-click, **Inspect**) and open the **Network** tab.
3. Type `/api` in the filter box.
4. Click any channel in Discord so requests show up.
5. Click a request named `messages?limit=50` or similar, then open **Headers**.
6. Under **Request Headers**, find `authorization` and copy its value. That's your token.

Your token gives full access to your account. Don't send it to anyone or paste it into a website. If it gets out, change your Discord password, which cancels it.

The program keeps it in memory, never saves it, and only sends it to discord.com.

## Delete messages

1. Paste your token and press **Load**.
2. Tick what you want. Ticking a server covers all its channels. The arrow opens it so you can tick single ones.
3. Choose everything, or only messages with images, videos or files. The whole message goes, including its text.
4. To delete only the newest ones in each ticked row, type a number.
5. Press **Delete my messages**. It counts first and asks you to confirm, then shows the speed and roughly how long is left.

Try it with the number set to 5 first.

## Good to know

- Discord limits how fast you can delete, so thousands of messages take hours.
- Call notices and messages in closed threads usually can't be deleted.
- Only DMs that are open in your Discord are listed. For any other, like someone you blocked, paste their user ID next to **DM not listed?** and press **Add**. They aren't messaged.
- To get a user ID, turn on **Developer Mode** in Discord's settings (under **Advanced**), then right-click the person and pick **Copy User ID**. Blocked people are listed in Discord's settings or under **Friends**.
- Discord's search can miss messages. Run it again to catch the rest.
