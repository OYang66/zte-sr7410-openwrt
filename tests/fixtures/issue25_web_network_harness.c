/* SPDX-License-Identifier: GPL-2.0-only
 * Actual web_net.c plus extracted production TX/RX glue. No sockets/MMIO. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include "@WEB_HEADER@"
#include "@DIAG_HEADER@"
static struct web_runtime g_rt;
static uint8_t g_tx_frame[1536], last_frame[1536];
static uint32_t last_len, send_count;
static int send_result;
typedef int (*send_fn)(void *,int);
static int native_send(void *frame,int len) { assert(len>=0 && len<=1536);memcpy(last_frame,frame,len);last_len=len;send_count++;return send_result; }
static uint64_t nat(uint32_t off) { assert(off==UB6B3_ETH_SEND);return (uint64_t)(uintptr_t)native_send; }
static void dcache_clean(uint64_t a,uint64_t n) { (void)a;(void)n; }
void web_puts(const char *s) { (void)s; }
uint32_t web_now_ms(void) { return 10; }
int web_validate_pkg(const uint8_t *b,uint32_t n,const struct sr74_slot_geom *g,char *m,uint32_t c) { (void)b;(void)n;(void)g;(void)m;(void)c;return -1; }
const struct sr74_slot_geom *web_geom_6b3(void) { return NULL; }
@PRODUCTION_TX@
@PRODUCTION_RX_HOOK@
#include "@NET_SOURCE@"
static void f16(uint8_t *p,unsigned int v) { p[0]=v>>8;p[1]=v; }
static void f32(uint8_t *p,uint32_t v) { p[0]=v>>24;p[1]=v>>16;p[2]=v>>8;p[3]=v; }
static uint32_t read32(const uint8_t *p) { return ((uint32_t)p[0]<<24)|((uint32_t)p[1]<<16)|((uint32_t)p[2]<<8)|p[3]; }
static const uint8_t peer_mac[6]={2,3,4,5,6,7};
static const uint8_t peer_ip[4]={192,0,2,2};
static void ip_frame(uint8_t *f,int protocol,int payload_len) {
 memset(f,0,600);memcpy(f+6,peer_mac,6);f16(f+12,0x800);f[14]=0x45;f16(f+16,20+payload_len);f[23]=protocol;
 memcpy(f+26,peer_ip,4);memcpy(f+30,g_rt.server_ip,4);
}
static void tcp_frame(uint8_t *f,unsigned int flags,uint32_t seq,uint32_t ack,const char *payload) {
 unsigned int n=payload?strlen(payload):0;ip_frame(f,6,20+n);f16(f+34,12345);f16(f+36,80);f32(f+38,seq);f32(f+42,ack);f[46]=0x50;f[47]=flags;f16(f+48,4096);if(n)memcpy(f+54,payload,n);
 web_packet_hook(f,54+n);
}
int main(void) {
 uint8_t zero[6]={0}, valid[6]={2,0,0,0,0,1}, multicast[6]={1,0,0,0,0,1};
 assert(!web_mac_valid(zero) && !web_mac_valid(multicast) && web_mac_valid(valid));
 assert(web_io_observed(0,0,0)==WEB_IO_NO_RX);
 assert(web_io_observed(1,0,0)==WEB_IO_RX_ONLY);
 assert(web_io_observed(1,1,0)==WEB_IO_RX_TX_CALLS);
 assert(web_io_observed(1,1,1)==WEB_IO_TX_FAILED);
 memcpy(g_rt.server_mac,valid,6);memcpy(g_rt.server_ip,(uint8_t[]){192,0,2,1},4);memcpy(g_rt.client_ip,peer_ip,4);memcpy(g_rt.netmask,(uint8_t[]){255,255,255,0},4);
 web_net_init(&g_rt);
 uint8_t f[600]={0};memset(f,255,6);memcpy(f+6,peer_mac,6);f16(f+12,0x806);f16(f+14,1);f16(f+16,0x800);f[18]=6;f[19]=4;f16(f+20,1);memcpy(f+22,peer_mac,6);memcpy(f+28,peer_ip,4);memcpy(f+38,g_rt.server_ip,4);
 web_packet_hook(f,60);assert(send_count==1 && last_len==60 && last_frame[21]==2 && !memcmp(last_frame,peer_mac,6));
 ip_frame(f,17,8+244);f16(f+34,68);f16(f+36,67);f16(f+38,8+244);uint8_t *p=f+42;p[0]=1;p[1]=1;p[2]=6;memcpy(p+28,peer_mac,6);f32(p+236,0x63825363);p[240]=53;p[241]=1;p[242]=1;p[243]=255;
 web_packet_hook(f,42+244);assert(send_count==2 && last_frame[23]==17 && last_frame[42+242]==2);
 tcp_frame(f,2,1000,0,NULL);assert((last_frame[47]&0x12)==0x12);uint32_t ack=read32(last_frame+38)+1;
 tcp_frame(f,16,1001,ack,NULL);
 const char *get="GET / HTTP/1.1\r\nHost: 192.0.2.1\r\n\r\n";
 tcp_frame(f,24,1001,ack,get);assert(last_len>54 && memmem(last_frame+54,last_len-54,"HTTP/1.1 200",12));
 assert(g_rt.diag_rx_frames>=5 && g_rt.diag_tx_queued==send_count);
 send_result=-5;unsigned int failed_before=g_rt.diag_tx_failed;assert(web_eth_tx(f,60)==-5 && g_rt.diag_tx_failed==failed_before+1);
 unsigned int calls=send_count;assert(web_eth_tx(f,1537)==-1 && send_count==calls);
 puts("ARP, DHCP, HTTP, native TX failure and observation diagnostics passed; hardware NOT simulated");
 return 0;
}
