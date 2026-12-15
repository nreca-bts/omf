'use strict';

describe('Raw text editor', function () {
    const editor = document.getElementById('rawTextContainer');

    it('shows the saved text without marking it as edited', function () {
        expect(editor.value).toBe(gReadFile);
        expect(fileNeedsSave()).toBe(false);
    });

    it('detects an edit and clears the warning when the text is restored', function () {
        const original = editor.value;
        try {
            editor.value += '\nchanged';
            expect(fileNeedsSave()).toBe(true);
        } finally {
            editor.value = original;
        }
        expect(fileNeedsSave()).toBe(false);
    });
});
