`timescale 1ns/1ps
// Run the same APB transfers with the behavioral model or both generated
// Libero wrappers. A vendor run has no fallback to gpio_model.
module gpio_tb #(parameter STUCK=0);
    reg clk = 0, reset_n = 0, enable = 0, write = 0;
    reg [1:0] sel = 0;
    reg [7:0] addr = 0;
    reg [31:0] data = 0;
    wire [31:0] rdata [0:1];
    wire [1:0] ready, error;
    wire [15:0] out8, oe8;
    wire [20:0] out9, oe9;
    tri link;
    reg expected_initial;
    // Check the data on the first clock with the pad enabled, before the
    // APB readback. A stale high latch must never drive a requested low.
    reg [1:0] previous_oe = 0;
    always @(posedge clk) begin
        if (reset_n && ((oe8[0] && !previous_oe[0]) || (oe9[1] && !previous_oe[1])))
            if (link !== expected_initial)
                $fatal(1, "Stale latch at output enable");
        previous_oe <= {oe9[1],oe8[0]};
    end
    assign link = oe8[0] ? out8[0] : 1'bz;
    assign link = oe9[1] ? out9[1] : 1'bz;
    always #10 clk = ~clk;
    always @(posedge clk) if (reset_n && oe8[0] && oe9[1])
        $fatal(1, "Both output buffers enabled");

`define BUS(n) .PCLK(clk), .PRESETN(reset_n), .PSEL(sel[n]), .PENABLE(enable), \
    .PADDR(addr), .PWRITE(write), .PWDATA(data), .PRDATA(rdata[n]), \
    .PREADY(ready[n]), .PSLVERR(error[n])
`ifdef BVF_VENDOR
    CoreGPIO_P8_UPPER
`else
    gpio_model #(.WIDTH(16), .LINE(0), .STUCK(STUCK))
`endif
    p8 (`BUS(0), .GPIO_IN({15'b0,link}), .GPIO_OUT(out8), .GPIO_OE(oe8));
`ifdef BVF_VENDOR
    CoreGPIO_P9
`else
    gpio_model #(.WIDTH(21), .LINE(1), .STUCK(STUCK))
`endif
    p9 (`BUS(1), .GPIO_IN({19'b0,link,1'b0}), .GPIO_OUT(out9), .GPIO_OE(oe9));

    task automatic transfer(input integer pin, input bit wr, input [7:0] reg_addr,
                            input [31:0] value, input [31:0] mask);
        @(negedge clk);
        sel = 1 << pin; addr = reg_addr; write = wr; data = value;
        @(negedge clk);
        enable = 1;
        @(posedge clk);
        while (ready[pin] !== 1'b1) @(posedge clk);
        if (error[pin] !== 0) $fatal(1, "APB error");
        if (!wr && (rdata[pin] & mask) !== (value & mask))
            $fatal(1, "pin %d reg %h got %h expected %h mask %h",
                   pin, addr, rdata[pin], value, mask);
        @(negedge clk);
        sel = 0; enable = 0; write = 0;
    endtask

    task automatic configure(input integer pin, input [2:0] bits);
        transfer(pin, 1, 4*pin, bits, 0);
        transfer(pin, 0, 4*pin, bits, 7);
        if ((pin == 0 ? oe8[0] : oe9[1]) !== bits[2])
            $fatal(1, "Output enable did not follow CONFIG");
    endtask

    task automatic released;
        if (link !== 1'bz || {oe8[0],oe9[1]} !== 2'b00)
            $fatal(1, "Expected both buffers disabled");
    endtask

    task automatic drive(input integer tx, input bit level);
        integer rx;
        rx = 1 - tx;
        configure(rx, 2);
        configure(tx, 1);
        released();
        transfer(tx, 1, 8'ha0, level << tx, 0);
        transfer(tx, 0, 8'ha0, level << tx, 1 << tx);
        released();
        expected_initial = level;
        configure(tx, 5);
        if (link !== level) $fatal(1, "Wrong initial drive");
        repeat (5) @(posedge clk);
        transfer(rx, 0, 8'h90, level << rx, 1 << rx);
        transfer(tx, 1, 8'ha0, (!level) << tx, 0);
        repeat (5) @(posedge clk);
        if (link !== !level) $fatal(1, "Transition missed");
        transfer(rx, 0, 8'h90, (!level) << rx, 1 << rx);
        configure(tx, 2);
        released();
    endtask

    initial begin
        #100000;
        $fatal(1, "Timed out waiting for APB");
    end
    initial begin
        repeat (5) @(negedge clk);
        released();
        reset_n = 1;
        drive(0, 0);
        drive(0, 0); // repeat with the latch still high
        drive(0, 1);
        drive(1, 0);
        drive(1, 0);
        drive(1, 1);
        expected_initial = 0;
        configure(0, 5);
        reset_n = 0;
        repeat (3) @(negedge clk);
        released();
`ifdef BVF_VENDOR
        $display("PASS generated wrappers: direction, latch, input, release and reset");
`else
        $display("PASS behavioral model only: direction, latch, input, release and reset");
`endif
        $finish;
    end
endmodule
