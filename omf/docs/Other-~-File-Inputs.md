## Introduction

Models that read a data file, such as a load curve or meter data, show a file chooser: a **Choose File** button, the file's name, and **View**, **Edit** and **Clear** buttons. Changes you make with these buttons take effect when you click **Run Model**, which saves the file in the model's folder.

## Choosing a file

Click **Choose File** and pick a file from your computer. Its name appears next to the button. If you run the model without choosing a new file, it uses the file stored with the model, which for a new model is the example file the model starts with, if that input has one; an optional input with no example runs without a file.

## Viewing a file

**View** shows the file's contents, read-only, with its number of lines and characters: the file you chose, or else the copy stored with the model.

- Very large files show their first 1,000,000 characters.
- Binary files, such as the .h5 neural-network files some forecasting models take, cannot be shown as text.

## Editing a file

**Edit** opens the file's text for editing. Click **Save** to keep your changes; the word *edited* appears next to the file name, and the model uses the edited text the next time you click **Run Model**. **Cancel**, the Escape key or a click outside the box closes the editor; if you changed the text, you are asked before the changes are discarded.

Files over 5,000,000 characters cannot be edited in the browser. Edit them on your computer and choose them again.

## Clearing a file

**Clear** first discards a file you chose or edited but have not run yet, and returns to the stored copy. Clicking **Clear** again asks for confirmation, then deletes the stored copy from the model's folder the next time you run the model. If the model needs that file, choose another one before you run it.

## Models saved by older versions

Older versions of the OMF kept the text of most input files with the model's other inputs. Such a model still opens, and View and Edit show the saved text. The next time you run it, the text is saved in the model's folder as that input's file. The exception is [cyberInverters](Models-~-cyberInverters.md), whose files must be chosen again.
