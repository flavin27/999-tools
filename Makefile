CC ?= gcc
CFLAGS ?= -std=c11 -D_DEFAULT_SOURCE -Wall -Wextra -O2

fsbtext: src/fsbtext.c
	$(CC) $(CFLAGS) -o $@ $<

clean:
	rm -f fsbtext

.PHONY: clean
