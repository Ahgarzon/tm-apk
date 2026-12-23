// Nobody calls Ear.open() in the whole app: this does it before it starts.
extern void open_ear(void);
__attribute__((constructor)) static void start(void) { open_ear(); }
