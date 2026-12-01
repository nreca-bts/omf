## Introduction

Models that read a data file, such as a load curve or meter data, show a file chooser: a **Choose File** button, the file's name, and **View**, **Edit** and **Clear** buttons. Changes you make with these buttons take effect when you click **Run Model**.

Most models keep the file's text with the model's inputs. A few (demandResponse, hostingCapacity, hostingExpansion, newResDist and transformerPairing) save the file itself in the model's folder. The buttons work the same way in both cases; the differences are noted below.

## Choosing a file

Click **Choose File** and pick a file from your computer. Its name appears next to the button. If you run the model without choosing a new file, it uses the file stored with the model, which for a new model is the example file the model starts with.

## Viewing a file

**View** shows the file's contents, read-only, with its number of lines and characters. For a file saved in the model's folder, View loads the stored copy unless you have chosen a new file.

- Very large files show their first 1,000,000 characters.
- Binary files, such as the .h5 neural-network files some forecasting models take, cannot be shown as text.

## Editing a file

**Edit** opens the file's text for editing. Click **Save** to keep your changes; the word *edited* appears next to the file name, and the model uses the edited text the next time you click **Run Model**. **Cancel**, the Escape key or a click outside the box closes the editor; if you changed the text, you are asked before the changes are discarded.

Files over 5,000,000 characters cannot be edited in the browser. Edit them on your computer and choose them again.

## Clearing a file

- For most models, **Clear** asks for confirmation, then removes the file's text and name, so the model runs without it unless you choose another file.
- For models that save the file in their folder, **Clear** first discards a file you chose or edited but have not run yet, and returns to the stored copy. Clicking **Clear** again asks for confirmation, then deletes the stored copy from the model's folder the next time you run the model. If the model needs that file, choose another one before you run it.
