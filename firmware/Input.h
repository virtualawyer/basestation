// Copyright (C) 2024, Mark Qvist

// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
// GNU General Public License for more details.

// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.

#ifndef INPUT_H
  #define INPUT_H
  
  #define PIN_BUTTON pin_btn_usr1

  #define PRESSED LOW
  #define RELEASED HIGH

  #define EVENT_ALL                 0x00
  #define EVENT_CLICKS              0x01
  #define EVENT_BUTTON_DOWN         0x11
  #define EVENT_BUTTON_UP           0x12
  #define EVENT_BUTTON_CLICK        0x13
  #define EVENT_BUTTON_DOUBLE_CLICK 0x14
  #define EVENT_BUTTON_TRIPLE_CLICK 0x15
  
  int button_events = EVENT_CLICKS;
  int button_state = RELEASED;
  int debounce_state = button_state;
  unsigned long button_debounce_last = 0;
  unsigned long button_debounce_delay = 25;
  unsigned long button_down_last = 0;
  unsigned long button_up_last = 0;

  #if BASESTATION_ENABLED
    // Double-click detection, active only while BaseStation is enabled. A
    // short click is held back for one window so a second click can turn
    // the pair into EVENT_BUTTON_DOUBLE_CLICK; otherwise it is delivered
    // unchanged (same event, same duration) when the window expires.
    #define BASESTATION_DOUBLE_CLICK_WINDOW_MS 350
    #define BASESTATION_SHORT_CLICK_MAX_MS     700   // matches the stock "short click" threshold
    bool          basestation_click_pending  = false;
    unsigned long basestation_click_pending_at = 0;
    unsigned long basestation_click_pending_duration = 0;
  #endif

  // Forward declaration
  void button_event(uint8_t event, unsigned long duration);

  void input_init() {
    pinMode(PIN_BUTTON, INPUT_PULLUP);
  }

  void input_get_all_events() {
    button_events = EVENT_ALL;
  }

  void input_get_click_events() {
    button_events = EVENT_CLICKS;
  }

  void input_read() {
    int button_reading = digitalRead(PIN_BUTTON);
    if (button_reading != debounce_state) {
      button_debounce_last = millis();
      debounce_state = button_reading;
    }

    if ((millis() - button_debounce_last) > button_debounce_delay) {
      if (button_reading != button_state) {
        // State changed
        int previous_state = button_state;
        button_state = button_reading;

        if (button_events == EVENT_ALL) {
          if (button_state == PRESSED) {
            button_event(EVENT_BUTTON_DOWN, 0);
          } else if (button_state == RELEASED) {
            button_event(EVENT_BUTTON_UP, 0);
          }
        } else if (button_events == EVENT_CLICKS) {
          if (previous_state == PRESSED && button_state == RELEASED) {
            button_up_last = millis();
            unsigned long click_duration = button_up_last-button_down_last;
            #if BASESTATION_ENABLED
              if (basestation_enabled && click_duration < BASESTATION_SHORT_CLICK_MAX_MS) {
                if (basestation_click_pending && (button_up_last - basestation_click_pending_at) <= BASESTATION_DOUBLE_CLICK_WINDOW_MS) {
                  basestation_click_pending = false;
                  button_event(EVENT_BUTTON_DOUBLE_CLICK, click_duration);
                } else {
                  basestation_click_pending = true;
                  basestation_click_pending_at = button_up_last;
                  basestation_click_pending_duration = click_duration;
                }
              } else
            #endif
            button_event(EVENT_BUTTON_CLICK, click_duration);
          } else if (previous_state == RELEASED && button_state == PRESSED) {
            button_down_last = millis();
          }
        }
      }
    }

    #if BASESTATION_ENABLED
      if (basestation_click_pending && (millis() - basestation_click_pending_at) > BASESTATION_DOUBLE_CLICK_WINDOW_MS) {
        basestation_click_pending = false;
        button_event(EVENT_BUTTON_CLICK, basestation_click_pending_duration);
      }
    #endif

  }

  bool button_pressed() {
    if (button_state == PRESSED) {
      return true;
    } else {
      return false;
    }
  }

#endif