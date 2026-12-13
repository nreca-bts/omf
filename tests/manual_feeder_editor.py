"""Manual Chrome smoke test with optional Selenium 4.

Run python tests/manual_feeder_editor.py URL with a running editor's URL.
Use the /test suffix and sign in as an administrator to run Jasmine.
"""
import argparse
from urllib.parse import urlsplit


def check_editor(url):
    from selenium.webdriver import Chrome
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as conditions
    from selenium.webdriver.support.ui import WebDriverWait

    with Chrome() as browser:
        print("Use Chrome to sign in if prompted.")
        browser.get(url)
        wait = WebDriverWait(browser, 120)
        wait.until(conditions.presence_of_element_located((By.CSS_SELECTOR, '#feederInsert, #fileInsert')))
        if urlsplit(url).path.endswith('/test'):
            result = wait.until(conditions.presence_of_element_located((By.CSS_SELECTOR, '.jasmine-overall-result')))
            print(result.text)
            if 'jasmine-passed' not in result.get_attribute('class').split():
                raise AssertionError(result.text)
        errors = [item['message'] for item in browser.get_log('browser') if item['level'] == 'SEVERE']
        if errors:
            raise AssertionError('\n'.join(errors))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url', help='Feeder or raw text editor URL')
    check_editor(parser.parse_args().url)
