#ifndef SR7410_BCN_TAIL_H
#define SR7410_BCN_TAIL_H
static inline void sr7410_bcn_tail_encode(__le32 *out)
{
	out[0] = cpu_to_le32(0x00120000);
	out[1] = cpu_to_le32(0x00120018);
	out[2] = cpu_to_le32(0x04360014);
	out[3] = 0;
	out[4] = 0;
	out[5] = 0;
	out[6] = 0;
	out[7] = 0;
}
#endif
